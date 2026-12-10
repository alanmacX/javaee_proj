import re

_PLACEHOLDER_WRAP = re.compile(r"^[【\[{（(]+|[】\]}）)]+$")
_BLANK_PLACEHOLDER = re.compile(r"^[_\-\s.…·/]+$")
_NON_LABEL = re.compile(r"^[\d\s.\-/:%]+$")
_SKIP_VALUES = frozenset({"-", "—", "——", "无", "/", "N/A", "n/a", "暂无", "待定"})


def _clean_label(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    text = _PLACEHOLDER_WRAP.sub("", text).strip()
    text = text.rstrip(":：*＊").strip()
    if (
        not text
        or len(text) > 32
        or _BLANK_PLACEHOLDER.fullmatch(text)
        or _NON_LABEL.fullmatch(text)
    ):
        return ""
    return text


def _clean_value(raw: object) -> str:
    if raw is None or isinstance(raw, (list, dict)):
        return ""
    if isinstance(raw, bool):
        return "是" if raw else "否"
    if not isinstance(raw, (str, int, float)):
        return ""
    text = str(raw).strip()
    if not text or "\n" in text or len(text) > 120 or text in _SKIP_VALUES:
        return ""
    if text.startswith("=") and len(text) > 1:
        return ""
    return text


def _build_grid_labels(
    grids: list[dict] | None, written_addresses: set[str]
) -> dict[str, dict[str, str]]:
    labels: dict[str, dict[str, str]] = {}
    if not grids:
        return labels
    for grid in grids:
        rows = grid.get("rows") or []
        col_headers: dict[int, str] = {}
        is_multi_col = len(grid.get("columns") or []) > 1
        if is_multi_col:
            header_rows = [row for row in rows if row.get("isHeader")]
            if not header_rows and len(rows) >= 2:
                first_cells = rows[0].get("cells") or []
                if first_cells and not any(
                    cell.get("address") in written_addresses for cell in first_cells
                ):
                    header_rows = [rows[0]]
            for row in header_rows:
                col_idx = 0
                for cell in row.get("cells") or []:
                    span = max(1, int(cell.get("colSpan") or 1))
                    text = _clean_label(cell.get("value"))
                    if text and span == 1:
                        col_headers.setdefault(col_idx, text)
                    col_idx += span
        for row in rows:
            if row.get("isHeader"):
                continue
            cells = row.get("cells") or []
            col_idx = 0
            for idx, cell in enumerate(cells):
                span = max(1, int(cell.get("colSpan") or 1))
                address = cell.get("address")
                if address:
                    entry = labels.setdefault(address, {})
                    if idx > 0:
                        left = cells[idx - 1]
                        if left.get("address") not in written_addresses:
                            if left_text := _clean_label(left.get("value")):
                                if len(left_text) <= 24:
                                    entry.setdefault("left", left_text)
                    if col_idx in col_headers and len(col_headers[col_idx]) <= 24:
                        entry.setdefault("col", col_headers[col_idx])
                col_idx += span
    return labels


def extract_memory_candidates(report: dict, grids: list[dict] | None = None) -> list[dict]:
    """Derive clean reusable key-value candidates from verified report patches."""
    patches = [
        p for p in (report.get("patches") or report.get("fields") or ())
        if isinstance(p, dict) and isinstance(p.get("address"), str)
    ]
    if not patches:
        return []
    written_addresses = {p["address"] for p in patches}
    grid_labels = _build_grid_labels(grids, written_addresses)
    raw_items: list[dict] = []
    values_by_label: dict[str, set[str]] = {}
    for patch in patches:
        value = _clean_value(patch.get("value"))
        if not value:
            continue
        address = patch["address"]
        grid_info = grid_labels.get(address, {})
        label = _clean_label(patch.get("field_name"))
        if not label:
            label = _clean_label(patch.get("placeholder"))
        if not label:
            label = grid_info.get("left", "")
        if not label:
            col_label = grid_info.get("col", "")
            group = _clean_label(patch.get("record_group"))
            if group and col_label and group != col_label and len(group) + len(col_label) + 1 <= 32:
                label = f"{group}·{col_label}"
            else:
                label = col_label
        if not label:
            continue
        source_type = "人工修订" if patch.get("source") == "人工修订" else "来源核验"
        values_by_label.setdefault(label, set()).add(value)
        raw_items.append({
            "label": label,
            "value": value,
            "address": address,
            "source_type": source_type,
        })
    seen_labels: set[str] = set()
    candidates: list[dict] = []
    for item in raw_items:
        label = item["label"]
        if len(values_by_label[label]) > 1 or label in seen_labels:
            continue
        seen_labels.add(label)
        candidates.append(item)
        if len(candidates) >= 20:
            break
    return candidates
