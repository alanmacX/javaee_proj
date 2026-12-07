from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import chain
from operator import attrgetter
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

from folio.documents.docx_read import (
    is_table_header,
    table_cell_address,
    target_text,
    word_targets,
)
from folio.documents.xlsx_read import EXCEL_ADDR_RE, EXCEL_COLUMNS, EXCEL_ROWS, read_xlsx_rows

_DENSE_SHEET_CELLS = 50_000
_HTML_COL_SPAN = 1_000
_HTML_ROW_SPAN = 65_534
_MERGE_COLUMN = attrgetter("col")


@dataclass(frozen=True)
class _GridMerge:
    row: int
    col: int
    rows: int
    cols: int
    source_rows: int
    source_cols: int


def table_grids(
    path: Path, *, generated: bool = False, written_addresses: Iterable[str] = ()
) -> list[dict]:
    """Return display-only table geometry without changing addressable blocks."""
    if path.suffix.lower() == ".xlsx":
        return _xlsx_grids(path, generated, written_addresses)
    if path.suffix.lower() == ".docx":
        grids = []
        document = Document(path)
        for index, table in enumerate(document.tables):
            grids.extend(_docx_grids(table, f"table:{index}", f"表格 {index + 1}", generated))
        seen_parts = set()
        for sec_idx, section in enumerate(document.sections):
            for kind, label_prefix, part in (
                ("header", "页眉表格", section.header),
                ("first_page_header", "首页页眉表格", section.first_page_header),
                ("even_page_header", "偶数页页眉表格", section.even_page_header),
                ("footer", "页脚表格", section.footer),
                ("first_page_footer", "首页页脚表格", section.first_page_footer),
                ("even_page_footer", "偶数页页脚表格", section.even_page_footer),
            ):
                if part is None or part.is_linked_to_previous or part._element in seen_parts:
                    continue
                seen_parts.add(part._element)
                for t_idx, table in enumerate(part.tables):
                    prefix = f"{kind}:{sec_idx}/table:{t_idx}"
                    grids.extend(
                        _docx_grids(table, prefix, f"{label_prefix} {t_idx + 1}", generated)
                    )
        requested = set(written_addresses)
        rows = [
            {"label": address, "cells": [_cell(address, item.text)], "isHeader": False}
            for address, item in word_targets(document)
            if address in requested and isinstance(item, Paragraph)
        ]
        if rows:
            grids.append({"id": "paragraphs", "label": "段落", "columns": ["内容"], "rows": rows})
        return grids
    return []


def _cell(address: str | None, value: str, row_span: int = 1, col_span: int = 1) -> dict:
    return {"address": address, "value": value, "rowSpan": row_span, "colSpan": col_span}


def _xlsx_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, ArrayFormula):
        return value.text or "="
    if isinstance(value, DataTableFormula):
        return f"=TABLE({', '.join(ref for ref in (value.r1, value.r2) if ref)})"
    return str(value)


def _xlsx_axes(rows, merges):
    used_rows = sorted(rows.keys() | {bound for m in merges for bound in (m.min_row, m.max_row)})
    columns = {column for cells in rows.values() for column in cells}
    used_columns = sorted(columns | {bound for m in merges for bound in (m.min_col, m.max_col)})
    if not used_rows:
        return [], [], False

    row_axis = range(used_rows[0], used_rows[-1] + 1)
    column_axis = range(used_columns[0], used_columns[-1] + 1)
    if len(row_axis) * len(column_axis) > _DENSE_SHEET_CELLS:
        # Project onto populated coordinates and merge edges. Preserve every value without padding
        # a sparse worksheet out to Excel's full row and column limits.
        return used_rows, used_columns, True
    return row_axis, column_axis, False


def _xlsx_merge_events(merges, rows, columns):
    starts = defaultdict(list)
    ends = defaultdict(list)
    if not merges:
        return starts, ends
    row_index = {row: index for index, row in enumerate(rows)}
    column_index = {column: index for index, column in enumerate(columns)}
    for merge in merges:
        top, bottom = row_index[merge.min_row], row_index[merge.max_row] + 1
        left, right = column_index[merge.min_col], column_index[merge.max_col] + 1
        for row in range(top, bottom, _HTML_ROW_SPAN):
            for col in range(left, right, _HTML_COL_SPAN):
                origin = row == top and col == left
                span = _GridMerge(
                    row,
                    col,
                    min(_HTML_ROW_SPAN, bottom - row),
                    min(_HTML_COL_SPAN, right - col),
                    merge.max_row - merge.min_row + 1 if origin else 0,
                    merge.max_col - merge.min_col + 1 if origin else 0,
                )
                starts[row].append(span)
                ends[row + span.rows].append(span)
    return starts, ends


def _xlsx_blanks(start, end, address, sparse):
    if sparse:
        for col in range(start, end, _HTML_COL_SPAN):
            yield _cell(None, "", col_span=min(_HTML_COL_SPAN, end - col))
    else:
        for col in range(start, end):
            yield _cell(address(col), "")


def _xlsx_row_cells(row_index, address, values, spans, width, sparse):
    cells = []
    next_column = 0
    values_in_order = iter(sorted(values.items()))
    current = next(values_in_order, None)
    for merge in chain(spans, (None,)):
        left = merge.col if merge is not None else width
        while current is not None and current[0] < left:
            col, value = current
            if col >= next_column:
                cells.extend(_xlsx_blanks(next_column, col, address, sparse))
                cells.append(_cell(address(col), _xlsx_value(value)))
                next_column = col + 1
            current = next(values_in_order, None)
        cells.extend(_xlsx_blanks(next_column, left, address, sparse))
        if merge is None:
            continue
        next_column = left + merge.cols
        if merge.row != row_index:
            continue
        if merge.source_rows:
            cell = _cell(address(left), _xlsx_value(values.get(left)), merge.rows, merge.cols)
            if (merge.rows, merge.cols) != (merge.source_rows, merge.source_cols):
                cell.update(sourceRowSpan=merge.source_rows, sourceColSpan=merge.source_cols)
        else:
            cell = _cell(None, "", merge.rows, merge.cols)
        cells.append(cell)
    return cells


def _xlsx_grid(sheet, generated, written):
    values, merges = read_xlsx_rows(sheet)
    for row, col in written:
        values.setdefault(row, {}).setdefault(col, "")
    rows, columns, sparse = _xlsx_axes(values, merges)
    grid = {"id": sheet.title, "label": sheet.title, "columns": [], "rows": []}
    if not rows:
        return grid

    column_index = {column: index for index, column in enumerate(columns)}
    column_labels = [get_column_letter(col) for col in columns]
    grid["columns"] = column_labels
    starts, ends = _xlsx_merge_events(merges, rows, columns)
    active = set()
    ordered = []
    for index, row in enumerate(rows):
        if index in starts or index in ends:
            active.difference_update(ends.get(index, ()))
            ordered = sorted(active, key=_MERGE_COLUMN)
            for span in sorted(starts.get(index, ()), key=_MERGE_COLUMN):
                position = bisect_left(ordered, span.col, key=_MERGE_COLUMN)
                before = ordered[position - 1] if position else None
                after = ordered[position] if position < len(ordered) else None
                if (before and before.col + before.cols > span.col) or (
                    after and span.col + span.cols > after.col
                ):
                    # A malformed overlap cannot be represented as an HTML table rowspan.
                    continue
                ordered.insert(position, span)
                active.add(span)

        def address(col: int) -> str:
            return f"{sheet.title}!{column_labels[col]}{row}"

        row_values = {column_index[col]: value for col, value in values.get(row, {}).items()}
        cells = _xlsx_row_cells(index, address, row_values, ordered, len(columns), sparse)
        grid["rows"].append({"label": str(row), "cells": cells, "isHeader": generated and row == 2})
    return grid


def _xlsx_grids(path, generated, written_addresses):
    written = defaultdict(list)
    for address in written_addresses:
        match = EXCEL_ADDR_RE.fullmatch(address)
        if match and len(match["row"]) <= len(str(EXCEL_ROWS)):
            row, col = int(match["row"]), column_index_from_string(match["col"])
            if 1 <= row <= EXCEL_ROWS and 1 <= col <= EXCEL_COLUMNS:
                written[match["sheet"]].append((row, col))
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        return [_xlsx_grid(sheet, generated, written[sheet.title]) for sheet in book.worksheets]
    finally:
        book.close()


def _docx_grids(table, prefix, label, generated=False):
    seen = {}
    rows = []
    nested = []
    width = len(table.columns)
    for row_index, row in enumerate(table.rows):
        row_cells = row.cells
        row_width = row.grid_cols_before + len(row_cells)
        width = max(width, row_width + row.grid_cols_after)
        cells = []
        if row.grid_cols_before:
            cells.append(_cell(None, "", col_span=row.grid_cols_before))
        for col_index, cell in enumerate(row_cells):
            if cell._tc in seen:
                top, anchor = seen[cell._tc]
                anchor["rowSpan"] = row_index - top + 1
                continue
            address = table_cell_address(prefix, row_index, col_index)
            anchor = _cell(address, target_text(cell), col_span=cell.grid_span)
            cells.append(anchor)
            seen[cell._tc] = row_index, anchor
            for index, subtable in enumerate(cell.tables):
                nested.extend(
                    _docx_grids(
                        subtable,
                        f"{address}/subtable:{index}",
                        f"{label} · {row_index + 1}-{row.grid_cols_before + col_index + 1}"
                        f" 子表格 {index + 1}",
                    )
                )
        rows.append((row_index, row_width, cells, is_table_header(row._tr)))
    grid_rows = []
    for row_index, row_width, cells, is_heading in rows:
        if row_width < width:
            cells.append(_cell(None, "", col_span=width - row_width))
        grid_rows.append(
            {
                "label": str(row_index + 1),
                "cells": cells,
                "isHeader": is_heading or (generated and row_index == 0),
            }
        )
    return [
        {
            "id": prefix,
            "label": label,
            "columns": [str(col + 1) for col in range(width)],
            "rows": grid_rows,
        },
        *nested,
    ]
