import re
from collections import defaultdict
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.rich_text import CellRichText
from openpyxl.utils import get_column_letter
from openpyxl.worksheet._reader import WorkSheetParser

from folio.documents.slots import writable

EXCEL_ROWS = 1048576
EXCEL_COLUMNS = 16384
CELL_BLOCK_LIMIT = 2000
EXCEL_ADDR_RE = re.compile(r"^(?P<sheet>.+)!\$?(?P<col>[A-Za-z]{1,3})\$?(?P<row>\d+)$")


def populated_rows(sheet):
    rows = defaultdict(dict)
    # Inspect the stored cells, since a styled row can extend the declared grid to XFD1048576.
    for (row, column), cell in sheet._cells.items():
        if cell.value is not None and cell.value != "":
            rows[row][column] = (
                str(cell.value) if isinstance(cell.value, CellRichText) else cell.value
            )
    return rows


def _read_xlsx_rows(sheet):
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
            values = {
                cell["column"]: cell["value"]
                for cell in cells
                if cell["value"] is not None and cell["value"] != ""
            }
            if values:
                rows[row] = values
        return rows, parser.merged_cells.mergeCell if parser.merged_cells else ()


def append_headers(sheet, rows):
    if len(rows) != 1 or sheet.merged_cells.ranges:
        return None
    row, cells = next(iter(rows.items()))
    if all(
        isinstance(value, str) and not writable(value) and not value.startswith("=")
        for value in cells.values()
    ) and len(set(cells.values())) == len(cells):
        return row, cells
    return None


def read_xlsx(path, add):
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        for sheet in book:
            rows, merges = _read_xlsx_rows(sheet)
            width = max((max(cells) for cells in rows.values()), default=0)
            compact = len(rows) * width > CELL_BLOCK_LIMIT
            for row, values in sorted(rows.items()):
                if compact:
                    last = get_column_letter(max(values))
                    text = " | ".join(
                        f"{get_column_letter(col)}: {value}"
                        for col, value in sorted(values.items())
                    )
                    add(f"{sheet.title}!A{row}:{last}{row}", text)
                else:
                    for col in range(1, width + 1):
                        if any(
                            merge.min_row <= row <= merge.max_row
                            and merge.min_col <= col <= merge.max_col
                            and (row, col) != (merge.min_row, merge.min_col)
                            for merge in merges
                        ):
                            continue
                        add(f"{sheet.title}!{get_column_letter(col)}{row}", values.get(col))
    finally:
        book.close()


def xlsx_structure(path: Path, append_starts=None):
    book = load_workbook(path)
    try:
        result = []
        for sheet in book:
            rows = populated_rows(sheet)
            header = append_headers(sheet, rows)
            header_row = min(rows, default=None)
            width = max((max(cells) for cells in rows.values()), default=0)
            result.append(
                {
                    "sheet": sheet.title,
                    "used_rows": len(rows),
                    "used_columns": width,
                    "header_row": header_row,
                    "append_start": (
                        append_starts.get(sheet.title)
                        if append_starts is not None
                        else header[0] + 1
                        if header
                        else None
                    ),
                    "headers": [
                        {"column": get_column_letter(column), "label": str(value)}
                        for column, value in sorted(rows.get(header_row, {}).items())
                    ],
                }
            )
        return result
    finally:
        book.close()
