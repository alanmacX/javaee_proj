import re

_PLACEHOLDER_PATTERN = (
    r"(?:"
    r"\{\{[^{}]+\}\}"
    r"|\{[^{}\n]{1,30}\}"
    r"|【\s*(?:待填|请填写|在此填写|必填)[^】]*】"
    r"|（\s*(?:待填|请填写|在此填写|必填)[^）]*）"
    r"|\(\s*(?:待填|请填写|在此填写|必填)[^)]*\)"
    r"|[_＿]{2,}"
    r"|［\s*］|\[\s*\]"
    r"|(?:待填写|待填|请填写|在此输入)"
    r")"
)
PLACEHOLDER_FULL_RE = re.compile(r"^\s*" + _PLACEHOLDER_PATTERN + r"\s*$")
INLINE_PLACEHOLDER_RE = re.compile(_PLACEHOLDER_PATTERN)
INLINE_MUSTACHE_RE = re.compile(r"\{\{[^{}]+\}\}")
INLINE_UNDERLINE_RE = re.compile(r"[_＿]{2,}")


def writable(text: str) -> bool:
    return not text.strip() or PLACEHOLDER_FULL_RE.fullmatch(text) is not None


def placeholder_spans(text):
    """Use the same supported placeholder conventions for discovery, writes and completion."""
    if writable(text):
        return [(0, len(text))]
    return [match.span() for match in INLINE_PLACEHOLDER_RE.finditer(text)]


def slot_span(text: str, placeholder: str = "") -> tuple[int, int]:
    if text.lstrip().startswith("="):
        raise ValueError("位置包含原有公式，禁止覆盖")
    if placeholder:
        matches = [
            match
            for match in re.finditer(re.escape(placeholder), text)
            if PLACEHOLDER_FULL_RE.fullmatch(placeholder)
        ]
    elif writable(text):
        return 0, len(text)
    else:
        matches = list(INLINE_PLACEHOLDER_RE.finditer(text))
    if len(matches) != 1:
        raise ValueError("位置包含原有内容或占位符不唯一，禁止覆盖")
    return matches[0].span()


def ordered_slots(entries, address):
    """Resolve all spans against the same text, then write from right to left."""
    ordered = sorted(entries, key=lambda entry: entry[0], reverse=True)
    for ((right, _), _), ((left, end), _) in zip(ordered, ordered[1:]):
        if end > right or left == right:
            raise ValueError(f"重复写入位置或占位符重叠：{address}")
    return ordered


def check_remaining_slot(original, current, span, previous):
    """Verify a continuation only touches unchanged template text between earlier writes."""
    replacements = sorted((slot_span(original, marker), value) for marker, value in previous)
    offset = 0
    parts = []
    start, end = span
    shift = 0
    for (left, right), value in replacements:
        filled_start = left + shift
        filled_end = filled_start + len(value)
        if (
            left < offset
            or (start < filled_end and end > filled_start)
            or (start == end == filled_start)
        ):
            raise ValueError("禁止覆盖已有产物中的已填写位置")
        parts.extend((original[offset:left], value))
        offset = right
        shift += len(value) - (right - left)
    if "".join(parts) + original[offset:] != current:
        raise ValueError("位置与原待填表格及填写记录不一致，禁止覆盖")


def revision_span(
    current: str, previous: str, original: str | None, placeholder: str = ""
) -> tuple[int, int]:
    if original is None:
        prefix = suffix = ""
    else:
        start, end = slot_span(original, placeholder)
        prefix, suffix = original[:start], original[end:]
    if current != prefix + previous + suffix:
        raise ValueError("无法确认原有填写值的位置，禁止覆盖")
    return len(prefix), len(prefix) + len(previous)


def edit_metadata(value, kind, prefix="", suffix=""):
    metadata = {"editable": True, "edit_value": value, "edit_type": kind}
    if prefix:
        metadata["edit_prefix"] = prefix
    if suffix:
        metadata["edit_suffix"] = suffix
    return metadata


def revision_entries(previous, address):
    prior = previous.get(address)
    return prior.get("slots", [prior]) if prior is not None else []


def revision_candidates(previous, address, original=None):
    entries = list(revision_entries(previous, address))
    if original is None:
        return entries
    markers = {entry.get("placeholder", "") for entry in entries}
    for start, end in placeholder_spans(original):
        marker = original[start:end]
        if marker in markers:
            continue
        try:
            slot_span(original, marker)
        except ValueError:
            continue
        entries.append({"placeholder": marker, "value": marker, "pending": True})
    return entries


def selected_revision(previous, address, placeholder="", *, original=None):
    entries = revision_candidates(previous, address, original)
    matches = [entry for entry in entries if entry.get("placeholder", "") == placeholder]
    if not placeholder and len(entries) == 1:
        return entries[0]
    if len(matches) == 1:
        return matches[0]
    if entries:
        raise ValueError("该位置含多个已填字段，请指定唯一的 placeholder")
    if placeholder:
        raise ValueError("指定的已填字段不存在")
    return None


def multi_revision_span(current, original, entries, selected, render_value=None):
    """Reconstruct the complete value before locating one previously filled field."""
    if original is None:
        raise ValueError("无法确认原有填写值的位置，禁止覆盖")
    replacements = sorted(
        ((slot_span(original, entry.get("placeholder", "")), entry) for entry in entries),
        key=lambda item: item[0],
    )
    parts, offset, length, selected_span = [], 0, 0, None
    for (start, end), entry in replacements:
        if start < offset:
            raise ValueError("填写记录中的占位符重叠")
        prefix = original[offset:start]
        value = str(entry["value"]) if render_value is None else render_value(entry)
        parts.extend((prefix, value))
        length += len(prefix)
        if entry is selected or (
            entry.get("pending")
            and selected.get("pending")
            and entry.get("placeholder", "") == selected.get("placeholder", "")
        ):
            selected_span = length, length + len(value)
        length += len(value)
        offset = end
    if "".join(parts) + original[offset:] != current or selected_span is None:
        raise ValueError("位置与原待填表格及填写记录不一致，禁止覆盖")
    return selected_span
