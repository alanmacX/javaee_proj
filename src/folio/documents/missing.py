"""Extract only explicit document addresses from missing-item descriptions."""

import re

from openpyxl.utils.cell import get_column_letter, range_boundaries

from folio.documents.preview_grid import table_grids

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
                    candidates.update(_range_targets(grids[0]["id"], match["start"], match["end"]))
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
