"""Extract only explicit document addresses from missing-item descriptions."""

import re

from openpyxl.utils.cell import get_column_letter, range_boundaries

from folio.documents.preview_grid import table_grids
from folio.documents.slots import PLACEHOLDER_FULL_RE
from folio.documents.xlsx_read import EXCEL_ADDR_RE, EXCEL_COLUMNS, EXCEL_ROWS

_WORD_ADDRESS = re.compile(
    r"(?<![A-Za-z0-9_:/])(?:(?:first_page_|even_page_)?(?:header|footer):\d+/)?"
    r"(?:paragraph:\d+|table:\d+/row:\d+/cell:\d+"
    r"(?:/subtable:\d+/row:\d+/cell:\d+)*)(?![A-Za-z0-9_/])"
)
_SINGLE_CELL = re.compile(
    r"(?<![\w$])(?P<start>\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})"
    r"(?::(?P<end>\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}))?(?![\w])"
)
_TEXT_ADDRESS = re.compile(r"line:\d+/offset:0(?:/slot:\d+)?")


def _range_targets(name, start, end):
    start = start.replace("$", "").upper()
    if not end:
        return {f"{name}!{start}"}
    region = start + ":" + end.replace("$", "").upper()
    left, top, right, bottom = range_boundaries(region)
    if left > right or top > bottom or (right - left + 1) * (bottom - top + 1) > 10000:
        return {f"{name}!{region}"}
    return {
        f"{name}!{get_column_letter(col)}{row}"
        for row in range(top, bottom + 1)
        for col in range(left, right + 1)
    }


def missing_targets(path, missing, *, grids=None):
    if not missing:
        return {}
    if path.suffix.lower() == ".xlsx":
        grids = table_grids(path) if grids is None else grids
        sheets = "|".join(
            re.escape(name)
            for grid in grids
            for name in (grid["id"], "'" + grid["id"].replace("'", "''") + "'")
        )
        reference = re.compile(
            rf"(?<![A-Za-z0-9_!$])(?P<sheet>{sheets})!\$?(?P<col>[A-Za-z]{{1,3}})"
            r"\$?(?P<row>[1-9][0-9]{0,6})"
            r"(?::(?P<end>\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}))?(?![A-Za-z0-9_])"
        )
        result = {}
        for item in missing:
            candidates = set()
            matches = list(reference.finditer(item))
            for match in matches:
                name = match["sheet"]
                if name.startswith("'"):
                    name = name[1:-1].replace("''", "'")
                coordinate = f"{match['col'].upper()}{match['row']}"
                candidates.update(_range_targets(name, coordinate, match["end"]))
            if not candidates and len(grids) == 1 and "!" not in item:
                for match in _SINGLE_CELL.finditer(item):
                    before, after = item[: match.start()].strip(), item[match.end() :].strip()
                    # A naked course/part code is not an address. Legacy bare coordinates require
                    # an entire address-only item or an explicitly delimited address fragment.
                    marked = (not before and not after) or (
                        before.endswith(("(", "（", "[", "【", "`"))
                        and after.startswith((")", "）", "]", "】", "`"))
                    )
                    if marked:
                        candidates.update(
                            _range_targets(grids[0]["id"], match["start"], match["end"])
                        )
            if any(
                not any(match.start() <= token.start() < match.end() for match in matches)
                for token in re.finditer(r"!\$?[A-Za-z0-9]", item)
            ) or any(item[match.end() :].startswith(":") for match in matches):
                candidates.add(f"地址无法识别：{item}")
            if candidates:
                result[item] = sorted(candidates)
        return result
    pattern = _WORD_ADDRESS if path.suffix.lower() == ".docx" else _TEXT_ADDRESS
    result = {}
    for item in missing:
        matches = list(pattern.finditer(item))
        addresses = {match[0] for match in matches}
        if any(
            not any(match.start() <= token.start() < match.end() for match in matches)
            for token in re.finditer(r"(?:paragraph|table|line):", item)
        ):
            addresses.add(f"地址无法识别：{item}")
        if addresses:
            result[item] = sorted(addresses)
    return result


def normalize_missing_targets(path, missing, targets=None, *, grids=None):
    """Validate an explicit missing-item contract; omitted targets use marked legacy addresses."""
    if targets is None:
        targets = {
            item: [{"address": address} for address in addresses]
            for item, addresses in {
                **dict.fromkeys(missing, []),
                **missing_targets(path, missing, grids=grids),
            }.items()
        }
    if not isinstance(targets, dict) or set(targets) - set(missing):
        raise ValueError("待补项目标的名称须属于 missing 列表")
    result = {}
    sheets = None
    if path.suffix.lower() == ".xlsx":
        grids = table_grids(path) if grids is None else grids
        sheets = {grid["id"] for grid in grids}
    for item in missing:
        entries = targets.get(item, [])
        if not isinstance(entries, list):
            raise ValueError("待补项目标须为地址对象列表")
        normalized = []
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("address"), str):
                raise ValueError("待补项目标须包含 address")
            address = entry["address"]
            if sheets is not None:
                match = EXCEL_ADDR_RE.fullmatch(address)
                if not match:
                    raise ValueError(f"待补项目标地址格式错误：{address}")
                sheet = match["sheet"]
                if sheet.startswith("'") and sheet.endswith("'"):
                    sheet = sheet[1:-1].replace("''", "'")
                col, row, _, _ = range_boundaries(f"{match['col']}{match['row']}")
                if sheet not in sheets or not (
                    1 <= col <= EXCEL_COLUMNS and 1 <= row <= EXCEL_ROWS
                ):
                    raise ValueError(f"待补项目标地址不存在：{address}")
                address = f"{sheet}!{get_column_letter(col)}{row}"
            else:
                pattern = _WORD_ADDRESS if path.suffix.lower() == ".docx" else _TEXT_ADDRESS
                if not pattern.fullmatch(address):
                    raise ValueError(f"待补项目标地址格式错误：{address}")
            placeholder = entry.get("placeholder") or ""
            if not isinstance(placeholder, str) or (
                placeholder and not PLACEHOLDER_FULL_RE.fullmatch(placeholder)
            ):
                raise ValueError("待补项目标 placeholder 须为支持的占位符")
            target = {"address": address, **({"placeholder": placeholder} if placeholder else {})}
            if target not in normalized:
                normalized.append(target)
        result[item] = normalized
    return result


def report_missing_targets(path, report, *, grids=None):
    missing = report.get("missing") or []
    if report.get("missing_targets_version") == 2:
        return normalize_missing_targets(
            path, missing, report.get("missing_targets") or {}, grids=grids
        )
    # Version 1 targets were inferred from prose, including false positives such as CS101.
    legacy = missing_targets(path, missing, grids=grids)
    return {item: [{"address": address} for address in legacy.get(item, [])] for item in missing}
