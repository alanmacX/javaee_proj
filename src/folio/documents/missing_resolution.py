"""Require this run's explicit evidence selection before automatically closing old items."""

import re
import unicodedata

_SIGNS = "+-−＋－"
_JOINERS = "-−－./"


def citation_key(source):
    return tuple(
        source.get(key, "display" if key == "value_mode" else None)
        for key in (
            "document_id",
            "source_task_id",
            "address",
            "quote",
            "value_mode",
        )
    )


def _identifier_character(character):
    return bool(character) and (character.isascii() and (character.isalnum() or character == "_"))


def _numeric_start(value):
    for character in value:
        if character.isspace() or unicodedata.category(character) == "Sc":
            continue
        return character.isdigit()
    return False


def _whole_token(context, start, end, value):
    left = context[start - 1] if start else ""
    right = context[end] if end < len(context) else ""
    if _identifier_character(value[0]):
        if _identifier_character(left):
            return False
        if left in _JOINERS and start > 1 and _identifier_character(context[start - 2]):
            return False
        if left == "," and value[0].isdigit() and start > 1 and context[start - 2].isdigit():
            return False
    if _identifier_character(value[-1]):
        if _identifier_character(right):
            return False
        if right in _JOINERS and end + 1 < len(context) and _identifier_character(context[end + 1]):
            return False
        if (
            right == ","
            and value[-1].isdigit()
            and end + 1 < len(context)
            and context[end + 1].isdigit()
        ):
            return False
    if value[-1].isdigit() and right and right in "%‰‱":
        return False
    if _numeric_start(value):
        index = start - 1
        while index >= 0 and (
            context[index].isspace() or unicodedata.category(context[index]) == "Sc"
        ):
            index -= 1
        if index >= 0 and context[index] in _SIGNS:
            return False
    if value[0] in _SIGNS and _identifier_character(left):
        return False
    return True


def _token_supported(token, quote, context):
    for quoted in re.finditer(re.escape(quote), context):
        for match in re.finditer(re.escape(token), quote):
            start, end = quoted.start() + match.start(), quoted.start() + match.end()
            if _whole_token(context, start, end, token):
                return True
    return False


def _verbatim_supported(value, source, contexts):
    quote = source.get("quote", "")
    context = contexts.get(citation_key(source))
    if not value.strip() or not quote or not isinstance(context, str):
        return False
    if _token_supported(value, quote, context):
        return True
    parts = [part for part in re.split(r"[\s/／、,，;；]+", value.strip()) if part]
    if len(parts) >= 2 and all(_token_supported(part, quote, context) for part in parts):
        return True
    return False


def _text_location(address):
    if address.startswith("line:") and "/slot:" in address:
        base, _, slot = address.rpartition("/slot:")
        return base, int(slot)
    return address, None


def matches_target(patch, target):
    patch_address, patch_slot = _text_location(patch["address"])
    target_address, target_slot = _text_location(target["address"])
    if patch_address != target_address:
        return False
    patch_slot = patch.get("slot_index") if patch.get("slot_index") is not None else patch_slot
    target_slot = target.get("slot_index") if target.get("slot_index") is not None else target_slot
    if patch_slot is None and patch_address.startswith("line:"):
        # The text writer accepts an address without /slot only for a single original slot.
        patch_slot = 0
    if target_slot is not None and patch_slot != target_slot:
        return False
    return not target.get("placeholder") or patch.get("placeholder") == target["placeholder"]


def _sources(patch):
    sources = list(patch.get("sources") or [])
    for value in (patch.get("derivation") or {}).get("inputs", []):
        sources.extend(value.get("sources") or [])
        sources.extend(value.get("unit_sources") or [])
    return sources


def current_evidence(
    targets, written, task_id, selected_documents, *, values_verified=False, evidence_contexts=None
):
    if not targets:
        return None
    selected = set(selected_documents or [])
    evidence = []
    for target in targets:
        matching = [patch for patch in written if matches_target(patch, target)]
        if not matching:
            return None
        for patch in matching:
            sources = _sources(patch)
            if not sources or not all(
                (
                    source.get("document_id") == "task_input"
                    and source.get("source_task_id") == task_id
                )
                or (
                    source.get("document_id") != "task_input"
                    and bool(source.get("document_id"))
                    and (not selected or source.get("document_id") in selected)
                )
                for source in sources
            ):
                return None
            value = patch.get("value")
            if type(value) in (int, float, bool) or patch.get("data_type") == "date":
                if not values_verified:
                    return None
            elif not all(
                _verbatim_supported(str(value), source, evidence_contexts or {})
                for source in sources
            ):
                return None
            evidence.extend(source for source in sources if source not in evidence)
    return evidence


def resolution_record(description, targets, sources, *, task_id=None, method=None):
    return {
        "description": description,
        "targets": targets,
        **({"task_id": task_id} if task_id else {}),
        "method": method
        or (
            "selected_supplement"
            if any(source.get("document_id") != "task_input" for source in sources)
            else "current_instruction"
        ),
        "sources": sources,
    }


def resolution_history(prior, additions, task_id=None):
    history = list(prior.get("resolved_history") or [])
    for record in [*(prior.get("resolved_this_run") or []), *additions]:
        if record not in history:
            history.append(record)
    current = [record for record in history if task_id and record.get("task_id") == task_id]
    if task_id is None:
        current = additions
    return {"resolved_this_run": current, "resolved_history": history}
