"""Final-file target validation and current-turn evidence checks for missing items."""

import re
import unicodedata
from collections import defaultdict

from docx import Document

from folio.documents.docx_read import target_text, word_targets
from folio.documents.docx_write import docx_editable_cells
from folio.documents.preview_grid import table_grids
from folio.documents.slots import placeholder_spans, writable
from folio.documents.validation import DocumentValidationError
from folio.documents.xlsx_write import xlsx_editable_cells

_SIGNS = "+-−＋－"
_JOINERS = "-−－./"


def citation_key(source):
    return tuple(
        source.get(key, "display" if key == "value_mode" else None)
        for key in ("document_id", "source_task_id", "address", "quote", "value_mode")
    )


def _previous_patches(report):
    grouped = defaultdict(list)
    for patch in report.get("patches") or ():
        grouped[patch["address"]].append(patch)
    return {
        address: patches[0] if len(patches) == 1 else {"slots": patches}
        for address, patches in grouped.items()
    }


def _incomplete(target):
    address, marker = target["address"], target.get("placeholder", "")
    raise DocumentValidationError(
        "missing_target_incomplete",
        ["missing_targets", address],
        f"待补项的目标位置仍缺少内容：{address}{' · ' + marker if marker else ''}。"
        "没有可靠来源时请保留该待补项，不要用空列表清除。",
        received=target,
    )


def validate_missing_targets(path, targets, report, *, original=None):
    flat = [target for entries in targets.values() for target in entries]
    if not flat:
        return
    grids = table_grids(path)
    cells = {
        cell["address"]: cell["value"]
        for grid in grids
        for row in grid["rows"]
        for cell in row["cells"]
        if cell["address"] is not None
    }
    if path.suffix.lower() == ".docx":
        cells.update({address: target_text(item) for address, item in word_targets(Document(path))})
    editable_cells = xlsx_editable_cells if path.suffix.lower() == ".xlsx" else docx_editable_cells
    verified = editable_cells(
        path,
        original,
        _previous_patches(report),
        report.get("kind") == "generated_table",
        {target["address"] for target in flat},
    )
    for target in flat:
        address, marker = target["address"], target.get("placeholder", "")
        text = cells.get(address, "")
        slot_index = target.get("slot_index")
        if marker or slot_index is not None:
            metadata = verified.get(address, {})
            choices = metadata.get("edit_slots", [metadata])
            matching = [
                choice
                for choice in choices
                if (
                    choice.get("slot_index") == slot_index
                    if slot_index is not None
                    else choice.get("placeholder") == marker
                )
            ]
            field = matching[0] if len(matching) == 1 else None
            if (
                field is None
                and slot_index is None
                and len(choices) == 1
                and metadata.get("editable")
            ):
                field = metadata
            patches = [p for p in report.get("patches", []) if p.get("address") == address]
            matching = [
                patch
                for patch in patches
                if (
                    patch.get("slot_index") == slot_index
                    if slot_index is not None
                    else patch.get("placeholder") == marker
                )
            ]
            if not matching and field and slot_index is not None:
                matching = [
                    patch
                    for patch in patches
                    if patch.get("slot_index") is None
                    and patch.get("placeholder", "") == field.get("placeholder", "")
                ]
            written = matching[0] if len(matching) == 1 else None
            incomplete = (
                field is None
                or written is None
                or field.get("pending")
                or bool(marker and field.get("placeholder") != marker)
                or bool(placeholder_spans(str(written["value"])))
            )
        else:
            incomplete = bool(placeholder_spans(text)) or any(
                patch.get("address") == address and writable(str(patch.get("value", "")))
                for patch in report.get("patches") or ()
            )
        if incomplete:
            _incomplete(target)


def _ident_char(ch):
    return bool(ch) and ch.isascii() and (ch.isalnum() or ch == "_")


def _numeric_start(value):
    for ch in value:
        if ch.isspace() or unicodedata.category(ch) == "Sc":
            continue
        return ch.isdigit()
    return False


def _whole_token(context, start, end, value):
    left = context[start - 1] if start else ""
    right = context[end] if end < len(context) else ""
    if _ident_char(value[0]):
        if _ident_char(left):
            return False
        if left in _JOINERS and start > 1 and _ident_char(context[start - 2]):
            return False
        if left == "," and value[0].isdigit() and start > 1 and context[start - 2].isdigit():
            return False
    if _ident_char(value[-1]):
        if _ident_char(right):
            return False
        if right in _JOINERS and end + 1 < len(context) and _ident_char(context[end + 1]):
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
        idx = start - 1
        while idx >= 0 and (context[idx].isspace() or unicodedata.category(context[idx]) == "Sc"):
            idx -= 1
        if idx >= 0 and context[idx] in _SIGNS:
            return False
    if value[0] in _SIGNS and _ident_char(left):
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
    return len(parts) >= 2 and all(_token_supported(part, quote, context) for part in parts)


def _matches_target(patch, target):
    if patch["address"] != target["address"]:
        return False
    target_slot = target.get("slot_index")
    if target_slot is not None and patch.get("slot_index") != target_slot:
        return False
    return not target.get("placeholder") or patch.get("placeholder") == target["placeholder"]


def _patch_sources(patch):
    sources = list(patch.get("sources") or [])
    for inp in (patch.get("derivation") or {}).get("inputs", []):
        sources.extend(inp.get("sources") or [])
        sources.extend(inp.get("unit_sources") or [])
    return sources


def current_evidence(
    targets, written, task_id, selected_documents, *, values_verified=False, evidence_contexts=None
):
    if not targets:
        return None
    selected = set(selected_documents or [])
    evidence = []
    for target in targets:
        matching = [patch for patch in written if _matches_target(patch, target)]
        if not matching:
            return None
        for patch in matching:
            sources = _patch_sources(patch)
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
    current = (
        additions
        if task_id is None
        else [record for record in history if record.get("task_id") == task_id]
    )
    return {"resolved_this_run": current, "resolved_history": history}
