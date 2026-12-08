import logging
import re
from collections import defaultdict
from itertools import chain
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.read_only import ReadOnlyCell
from openpyxl.cell.rich_text import CellRichText
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet._reader import WorkSheetParser
from openpyxl.worksheet.cell_range import CellRange

from folio.documents.slots import placeholder_spans, writable
from folio.documents.xlsx_display import cell_display, formula_cache_metadata

logger = logging.getLogger(__name__)

EXCEL_ROWS = 1048576
EXCEL_COLUMNS = 16384
CELL_BLOCK_LIMIT = 2000
EXCEL_ADDR_RE = re.compile(r"^(?P<sheet>.+)!\$?(?P<col>[A-Za-z]{1,3})\$?(?P<row>\d+)$")
EXCEL_COMPACT_ROW_RE = re.compile(r"A(\d+):[A-Z]{1,3}\1")


def populated_rows(sheet):
    rows = defaultdict(dict)
    # Inspect the stored cells, since a styled row can extend the declared grid to XFD1048576.
    for (row, column), cell in sheet._cells.items():
        if cell.value is not None and cell.value != "":
            rows[row][column] = (
                str(cell.value) if isinstance(cell.value, CellRichText) else cell.value
            )
    return rows


def read_xlsx_rows(sheet, *, with_metadata=False, min_row=None, max_row=None):
    book = sheet.parent
    rows = {}
    # Read the XML rows directly rather than padding to the declared worksheet bounds.
    with sheet._get_source() as source:
        parser = WorkSheetParser(
            source,
            sheet._shared_strings,
            data_only=book.data_only,
            epoch=book.epoch,
            date_formats=book._date_formats,
            timedelta_formats=book._timedelta_formats,
        )
        for row, cells in parser.parse():
            if max_row is not None and row > max_row:
                break
            if min_row is not None and row < min_row:
                continue
            values = {}
            for cell in cells:
                if cell["value"] is None or cell["value"] == "":
                    continue
                value = cell["value"]
                if with_metadata:
                    record = ReadOnlyCell(sheet, row, cell["column"], value,
                                          cell["data_type"], cell["style_id"])
                    value = cell_display(value, record.number_format, record.data_type)
                    if record.data_type == "f" and getattr(record.value, "ref", None):
                        value["formula_ref"] = record.value.ref
                values[cell["column"]] = value
            if values:
                rows[row] = values
        merges = parser.merged_cells.mergeCell if parser.merged_cells else ()
    if with_metadata:
        ranges = [
            (CellRange(cell["formula_ref"]), f"{sheet.title}!{get_column_letter(column)}{row}")
            for row, values in rows.items() for column, cell in values.items()
            if cell.get("formula_ref")
        ]
        for row, values in rows.items():
            for column, cell in values.items():
                if cell["cell_type"] == "f":
                    continue
                for region, anchor in ranges:
                    if region.min_row <= row <= region.max_row and (
                        region.min_col <= column <= region.max_col
                    ):
                        cached = formula_cache_metadata(cell)
                        cell.update(cached)
                        cell.update(cell_type="array_result", formula_anchor=anchor)
                        cell["formula_notice"] = (
                            "该格属于公式范围的缓存结果；" + cached["formula_notice"]
                        )
                        break
    return rows, merges


def append_headers(sheet, rows):
    if not rows:
        return None
    header = max(rows)
    cells = rows[header]
    if any(region.max_row >= header for region in sheet.merged_cells.ranges):
        return None
    if len(rows) > 1:
        # Allow up to 2 banner/title rows above the header (e.g. Row 1 merged title + Row 2 header).
        if len(rows) > 3 or len(cells) < 2:
            return None
        if any(len(rows[r]) != 1 for r in rows if r < header):
            return None
    return (header, cells) if _valid_headers(cells) else None


def _valid_headers(cells):
    return (
        bool(cells)
        and all(
            isinstance(value, str) and not placeholder_spans(value) and not value.startswith("=")
            for value in cells.values()
        )
        and len(set(cells.values())) == len(cells)
    )


def formula_ranges(sheet):
    return [
        CellRange(cell.value.ref)
        for cell in sheet._cells.values()
        if cell.data_type == "f" and getattr(cell.value, "ref", None)
    ]


def _next_existing_row(sheet, rows, header_row, columns, written_addresses):
    if not _valid_headers(columns):
        return None
    last = max(rows)
    blocked = [
        (row, row)
        for row, cells in rows.items()
        if row > header_row
        and any(col in columns and not writable(str(value)) for col, value in cells.items())
    ]
    blocked.extend(
        (int(cell["row"]), int(cell["row"]))
        for address in written_addresses
        if (cell := EXCEL_ADDR_RE.fullmatch(address)) and cell["sheet"] == sheet.title
    )
    blocked.extend(
        (region.min_row, region.max_row)
        for region in chain(sheet.merged_cells.ranges, formula_ranges(sheet))
        if any(region.min_col <= col <= region.max_col for col in columns)
    )
    materialized = defaultdict(set)
    for row, col in sheet._cells:
        if row > last and col in columns:
            materialized[row].add(col)
    extra_rows = sorted(row for row, cols in materialized.items() if cols == columns.keys())
    intervals = iter(sorted(blocked))
    interval = next(intervals, None)
    for row in chain(range(header_row + 1, last + 1), extra_rows):
        while interval is not None and interval[1] < row:
            interval = next(intervals, None)
        if interval is None or row < interval[0]:
            return row
    return None


def read_xlsx(path, add):
    book = load_workbook(path, read_only=True, data_only=False)
    cached_book = None
    try:
        for sheet in book:
            rows, merges = read_xlsx_rows(sheet, with_metadata=True)
            if any(cell["cell_type"] == "f" for row in rows.values() for cell in row.values()):
                if cached_book is None:
                    cached_book = load_workbook(path, read_only=True, data_only=True)
                # Formula text remains authoritative. A separate read exposes only labelled caches.
                try:
                    cached_rows, _ = read_xlsx_rows(cached_book[sheet.title], with_metadata=True)
                except Exception as exc:
                    logger.warning(
                        "Excel formula cache unavailable error_type=%s", type(exc).__name__
                    )
                    cached_rows = {}
                for row, values in rows.items():
                    for column, cell in values.items():
                        if cell["cell_type"] == "f":
                            cell.update(formula_cache_metadata(
                                cached_rows.get(row, {}).get(column)
                            ))
            unsupported = sum(not cell["format_supported"] for row in rows.values()
                              for cell in row.values())
            if unsupported:
                logger.warning(
                    "Excel display formatting fell back to raw values cells=%d", unsupported
                )
            width = max((max(cells) for cells in rows.values()), default=0)
            compact = len(rows) * width > CELL_BLOCK_LIMIT
            for row, values in sorted(rows.items()):
                if compact:
                    last = get_column_letter(max(values))
                    text = " | ".join(
                        f"{get_column_letter(col)}: {value['display_text']}"
                        for col, value in sorted(values.items())
                    )
                    add(f"{sheet.title}!A{row}:{last}{row}", text, cells=[
                        {"address": f"{sheet.title}!{get_column_letter(col)}{row}", **value}
                        for col, value in sorted(values.items())
                    ])
                else:
                    for col in range(1, width + 1):
                        if any(
                            merge.min_row <= row <= merge.max_row
                            and merge.min_col <= col <= merge.max_col
                            and (row, col) != (merge.min_row, merge.min_col)
                            for merge in merges
                        ):
                            continue
                        metadata = values.get(col) or cell_display(None)
                        add(f"{sheet.title}!{get_column_letter(col)}{row}",
                            metadata["display_text"], **metadata)
    finally:
        book.close()
        if cached_book is not None:
            cached_book.close()


def xlsx_structure(path: Path, append_starts=None, written_addresses=frozenset()):
    book = load_workbook(path)
    try:
        result = []
        for sheet in book:
            rows = populated_rows(sheet)
            header = append_headers(sheet, rows)
            header_row = min(rows, default=None)
            columns = rows.get(header_row, {})
            if append_starts is not None:
                append_start = append_starts.get(sheet.title)
            elif header and header[0] < EXCEL_ROWS:
                append_start = header[0] + 1
            else:
                append_start = None
            width = max((max(cells) for cells in rows.values()), default=0)
            result.append(
                {
                    "sheet": sheet.title,
                    "used_rows": len(rows),
                    "used_columns": width,
                    "header_row": header_row,
                    "row_index_base": 1,
                    "append_start": append_start,
                    "next_row": (
                        append_start
                        if append_start is not None
                        else _next_existing_row(sheet, rows, header_row, columns, written_addresses)
                    ),
                    "headers": [
                        {"column": get_column_letter(column), "label": str(value)}
                        for column, value in sorted(columns.items())
                    ],
                }
            )
        return result
    finally:
        book.close()


def xlsx_source_structure(blocks: list[dict]) -> list[dict]:
    """Derive source Excel sheet structure directly from indexed blocks without openpyxl I/O."""
    sheets: dict[str, dict] = {}
    for offset, block in enumerate(blocks):
        address = block["address"]
        sheet, sep, coord = address.rpartition("!")
        if not sep:
            continue
        info = sheets.get(sheet)
        if info is None:
            info = {
                "sheet": sheet,
                "used_rows": 0,
                "used_columns": 0,
                "header_row": None,
                "row_index_base": 1,
                "block_offset_start": offset,
                "block_offset_end": offset,
                "headers": [],
                "_seen_rows": set(),
            }
            sheets[sheet] = info
        info["block_offset_end"] = offset
        if match := EXCEL_COMPACT_ROW_RE.fullmatch(coord):
            row_num = int(match[1])
            info["used_rows"] += 1
            cells = block.get("cells") or []
            if cells:
                last_col = cells[-1]["address"].rpartition("!")[2]
                col_letters = re.sub(r"\d+$", "", last_col)
                if col_letters:
                    info["used_columns"] = max(
                        info["used_columns"], column_index_from_string(col_letters)
                    )
            if info["header_row"] is None:
                info["header_row"] = row_num
                info["headers"] = [
                    {
                        "column": re.sub(r"\d+$", "", c["address"].rpartition("!")[2]),
                        "label": str(c.get("display_text", "")),
                    }
                    for c in cells
                ]
        elif cell_match := EXCEL_ADDR_RE.fullmatch(address):
            row_num = int(cell_match["row"])
            col_label = cell_match["col"].upper()
            col_num = column_index_from_string(col_label)
            info["used_columns"] = max(info["used_columns"], col_num)
            info["_seen_rows"].add(row_num)
            if info["header_row"] is None or row_num < info["header_row"]:
                info["header_row"] = row_num
                info["headers"] = []
            if row_num == info["header_row"] and block.get("text"):
                info["headers"].append({"column": col_label, "label": block["text"]})
    result = []
    for info in sheets.values():
        seen = info.pop("_seen_rows")
        if seen and not info["used_rows"]:
            info["used_rows"] = len(seen)
        result.append(info)
    return result
