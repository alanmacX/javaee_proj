import math
from collections import defaultdict
from copy import copy
from datetime import datetime

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.cell.rich_text import CellRichText
from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import coordinate_to_tuple
from openpyxl.worksheet.cell_range import CellRange

from folio.documents.slots import slot_span, writable
from folio.documents.xlsx_read import (
    EXCEL_ADDR_RE,
    EXCEL_COLUMNS,
    EXCEL_ROWS,
    append_headers,
    populated_rows,
)


def _header_layouts(book):
    return {
        sheet.title: layout
        for sheet in book
        if (layout := append_headers(sheet, populated_rows(sheet))) is not None
    }


def _batch_patches(book, batches, layouts):
    patches, expected_cells, expected_rows = [], set(), set()
    for batch in batches:
        title = batch["sheet"]
        if title not in book.sheetnames:
            raise ValueError(f"工作表不存在：{title}")
        sheet = book[title]
        header_row = batch["header_row"] if batch["header_row"] is not None else 1
        if not 1 <= header_row < batch["start_row"] <= EXCEL_ROWS:
            raise ValueError("填写行必须在有效表头下方")
        if title in layouts and header_row != layouts[title][0]:
            raise ValueError(f"表头行与原模板不一致：{title}")
        header_cells = populated_rows(sheet).get(header_row, {})
        columns = []
        for label in batch["headers"]:
            matches = [
                col
                for col, value in header_cells.items()
                if value == label
                and not writable(label)
                and sheet.cell(header_row, col).data_type != "f"
            ]
            if len(matches) != 1:
                raise ValueError(f"列名不存在或不唯一：{title}!{label}")
            columns.append(matches[0])
        required = layouts[title][1] if title in layouts else columns
        for row, record in enumerate(batch["rows"], batch["start_row"]):
            expected_rows.add((title, row))
            expected_cells.update(f"{title}!{get_column_letter(col)}{row}" for col in required)
            for label, col, value in zip(batch["headers"], columns, record["values"], strict=True):
                if value is not None:
                    patches.append(
                        {
                            "address": f"{title}!{get_column_letter(col)}{row}",
                            "value": value,
                            "sources": record["sources"],
                            "data_type": batch["column_types"].get(label, ""),
                        }
                    )
    return patches, expected_cells, expected_rows


def _typed_value(value, kind, address):
    if kind == "date":
        try:
            date_value = datetime.fromisoformat(value)
            if date_value.tzinfo is not None:
                raise ValueError("Excel 日期不支持时区")
            return date_value
        except (TypeError, ValueError) as exc:
            raise ValueError(f"日期须用 ISO 格式：{address}") from exc
    if kind == "number" and type(value) not in (int, float):
        raise ValueError(f"该位置须填写数值：{address}")
    if kind == "boolean" and type(value) is not bool:
        raise ValueError(f"该位置须填写布尔值：{address}")
    if kind in {"text", "contact", "identifier"} and not isinstance(value, str):
        raise ValueError(f"该位置须填写文本：{address}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"数值无效：{address}")
    return value


def _replace_rich(text, start, end, value):
    parts = []
    offset = 0
    inserted = False
    for block in text:
        content = str(block)
        stop = offset + len(content)
        if stop > start and offset < end:
            left = max(0, start - offset)
            right = max(0, end - offset)
            content = content[:left] + ("" if inserted else value) + content[right:]
            inserted = True
        if content:
            if isinstance(block, str):
                parts.append(content)
            else:
                updated = copy(block)
                updated.text = content
                parts.append(updated)
        offset = stop
    return CellRichText(parts) if inserted else CellRichText(value)


def _set_value(cell, patch):
    original = "" if cell.value is None else str(cell.value)
    address = patch["address"]
    if isinstance(cell, MergedCell) or cell.data_type == "f" or original.lstrip().startswith("="):
        raise ValueError(f"位置包含公式或为合并从属单元格，禁止覆盖：{address}")
    try:
        start, end = slot_span(original, patch.get("placeholder", ""))
    except ValueError as exc:
        raise ValueError(f"{exc}：{address}") from exc
    value = _typed_value(patch["value"], patch.get("data_type"), address)
    if isinstance(cell.value, CellRichText):
        value = _replace_rich(cell.value, start, end, str(value))
    elif (start, end) != (0, len(original)):
        value = original[:start] + str(value) + original[end:]
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"
    if isinstance(value, datetime) and cell.number_format == "General":
        cell.number_format = "yyyy-mm-dd"
    return value


def _coordinates(address, book):
    match = EXCEL_ADDR_RE.fullmatch(address)
    if not match or match["sheet"] not in book.sheetnames:
        raise ValueError(f"不存在的位置：{address}")
    coordinate = f"{match['col'].upper()}{match['row']}"
    row, col = coordinate_to_tuple(coordinate)
    if not (1 <= row <= EXCEL_ROWS and 1 <= col <= EXCEL_COLUMNS):
        raise ValueError(f"超出 Excel 行列范围：{address}")
    return book[match["sheet"]], row, col


def _next_rows(layouts, bounds, appended):
    starts = {}
    for name, (header, _) in layouts.items():
        last = bounds[name][0]
        rows = appended[name]
        if rows and (min(rows) != last + 1 or len(rows) != max(rows) - last):
            raise ValueError(f"追加行须从第 {last + 1} 行开始且连续：{name}")
        following = max(max(rows, default=last), header) + 1
        if following <= EXCEL_ROWS:
            starts[name] = following
    return starts


def _write_cells(book, patches, layouts):
    bounds = {}
    formula_ranges = {}
    for sheet in book:
        rows = populated_rows(sheet)
        bounds[sheet.title] = (max(rows, default=0), max(map(max, rows.values()), default=0))
        formula_ranges[sheet.title] = [
            CellRange(cell.value.ref)
            for cell in sheet._cells.values()
            if cell.data_type == "f" and getattr(cell.value, "ref", None)
        ]
        if sheet.title in layouts:
            header, labels = layouts[sheet.title]
            if rows.get(header) != labels or sheet.merged_cells.ranges:
                raise ValueError(f"追加工作表的表头或合并布局与原模板不一致：{sheet.title}")
    expected = {}
    appended = defaultdict(set)
    positions = [(_coordinates(patch["address"], book), patch) for patch in patches]
    for (sheet, row, col), patch in sorted(positions, key=lambda item: item[0][1:]):
        address = f"{sheet.title}!{get_column_letter(col)}{row}"
        key = sheet.title, row, col
        if key in expected:
            raise ValueError(f"重复写入位置：{address}")
        if any(
            region.min_row <= row <= region.max_row and region.min_col <= col <= region.max_col
            for region in formula_ranges[sheet.title]
        ):
            raise ValueError(f"位置属于公式范围，禁止覆盖：{address}")
        last, width = bounds[sheet.title]
        layout = layouts.get(sheet.title)
        if layout and row > last:
            if col not in layout[1]:
                raise ValueError(f"追加位置超出原有表头：{address}")
            appended[sheet.title].add(row)
        elif (
            (row, col) not in sheet._cells
            and (row > last or col > width)
            and (last, row, col) != (0, 1, 1)
        ):
            raise ValueError(f"不存在的位置：{address}")
        cell = sheet.cell(row, col)
        if layout and row > last and row > layout[0] + 1 and not cell.has_style:
            cell._style = copy(sheet.cell(row - 1, col)._style)
        patch["address"] = address
        expected[key] = _set_value(cell, patch)
    return expected, _next_rows(layouts, bounds, appended)


def _same_value(cell, value):
    if type(value) is float:
        return type(cell.value) in (int, float) and math.isclose(cell.value, value, rel_tol=1e-12)
    if isinstance(value, (str, CellRichText)):
        return cell.data_type == "s" and cell.value == value
    return type(cell.value) is type(value) and cell.value == value


def _protected_structure(book):
    return {
        sheet.title: (
            frozenset(str(area) for area in sheet.merged_cells.ranges),
            {
                cell.coordinate: (
                    cell.value
                    if isinstance(cell.value, str)
                    else (dict(cell.value), getattr(cell.value, "text", None))
                )
                for cell in sheet._cells.values()
                if cell.data_type == "f"
            },
        )
        for sheet in book
    }


def write_xlsx(source, target, patches, batches, *, original):
    if source != original:
        original_book = load_workbook(original)
        try:
            layouts = _header_layouts(original_book)
        finally:
            original_book.close()
    book = load_workbook(source, rich_text=True)
    try:
        protected = _protected_structure(book)
        if source == original:
            layouts = _header_layouts(book)
        added, expected_cells, expected_rows = _batch_patches(book, batches, layouts)
        patches = [*patches, *added]
        expected, next_rows = _write_cells(book, patches, layouts)
        book.save(target)
    finally:
        book.close()

    verified = load_workbook(target, rich_text=True)
    try:
        if _protected_structure(verified) != protected:
            raise ValueError("Excel 公式或合并区域回读校验失败")
        for (name, row, col), value in expected.items():
            cell = verified[name].cell(row, col)
            if not _same_value(cell, value):
                raise ValueError(f"写入 Excel 后回读失败：{name}!{cell.coordinate}")
    finally:
        verified.close()

    validation = {}
    if batches:
        written_rows = expected_rows & {(sheet, row) for sheet, row, _ in expected}
        if written_rows != expected_rows:
            raise ValueError("写入行与批次计划不一致")
        written_cells = sum(patch["address"] in expected_cells for patch in patches)
        validation = {
            "expected_rows": len(expected_rows),
            "written_rows": len(written_rows),
            "expected_cells": len(expected_cells),
            "written_cells": written_cells,
            "missing_rate": 1 - written_cells / len(expected_cells),
        }
    if next_rows:
        validation["append_start"] = next_rows
    return patches, validation or None
