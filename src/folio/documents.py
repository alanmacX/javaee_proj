import math
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
from openpyxl.worksheet._reader import WorkSheetParser

SUPPORTED = {".txt", ".md", ".docx", ".xlsx"}
MAX_BLOCKS = 30000
MAX_TEXT = 5_000_000
CELL_BLOCK_LIMIT = 2000
EXCEL_ROWS = 1048576
EXCEL_COLUMNS = 16384
_TEXT_SLOT = re.compile(r"\{\{[^{}\r\n]+\}\}|_{2,}|［\s*］|\[\s*\]")


def _read_text(path: Path):
    raw = path.read_bytes()
    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        return raw.decode(encoding), encoding
    except UnicodeDecodeError:
        return raw.decode("gb18030"), "gb18030"


def _line_slots(text: str):
    marks = [(match.start(), match.end()) for match in _TEXT_SLOT.finditer(text)]
    if not marks and (not text.strip() or text.rstrip().endswith((":", "："))):
        start = len(text.rstrip())
        marks.append((start, start))
    return marks


def text_form_structure(path: Path, limit: int = 40):
    text, _ = _read_text(path)
    result = []
    for i, line in enumerate(text.splitlines()):
        slots = _line_slots(line)
        for j, (start, end) in enumerate(slots):
            address = f"line:{i}/offset:0"
            if len(slots) > 1:
                address += f"/slot:{j}"
            result.append({"address": address, "text": line[:200], "placeholder": line[start:end]})
            if len(result) >= limit:
                return result
    return result


def _write_text_form(source, target, patches):
    text, encoding = _read_text(source)
    lines = text.splitlines(keepends=True)
    updates = defaultdict(dict)
    for patch in patches:
        address = patch["address"]
        match = re.fullmatch(r"line:(\d+)/offset:0(?:/slot:(\d+))?", address)
        if not match or int(match[1]) >= len(lines):
            raise ValueError(f"不存在的位置：{address}")
        row = int(match[1])
        line = lines[row].rstrip("\r\n")
        locations = _line_slots(line)
        slot = int(match[2]) if match[2] is not None else 0
        if slot >= len(locations) or (match[2] is None and len(locations) != 1):
            raise ValueError(f"位置不是可填写的空字段：{address}")
        if slot in updates[row]:
            raise ValueError(f"重复写入位置：{address}")
        value = str(patch["value"])
        if len(value.splitlines()) != 1:
            raise ValueError(f"纯文本字段须为单行：{address}")
        start, end = locations[slot]
        updates[row][slot] = start, end, value
    for row, slots in updates.items():
        line = lines[row]
        for start, end, value in sorted(slots.values(), reverse=True):
            line = line[:start] + value + line[end:]
        lines[row] = line
    output = "".join(lines)
    target.write_bytes(output.encode(encoding))
    if target.read_bytes().decode(encoding) != output:
        raise ValueError("纯文本表单写入校验失败")
    return patches, None


def _populated_rows(sheet):
    rows = defaultdict(dict)
    # Inspect the stored cells, since a styled row can extend the declared grid to XFD1048576.
    for (row, column), cell in sheet._cells.items():
        if cell.value is not None and cell.value != "":
            rows[row][column] = cell.value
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


def _append_headers(sheet, rows):
    if len(rows) != 1 or sheet.merged_cells.ranges:
        return None
    row, cells = next(iter(rows.items()))
    if all(
        isinstance(value, str) and not writable(value) and not value.startswith("=")
        for value in cells.values()
    ) and len(set(cells.values())) == len(cells):
        return row, cells
    return None


def xlsx_structure(path: Path):
    book = load_workbook(path)
    try:
        result = []
        for sheet in book:
            rows = _populated_rows(sheet)
            headers = _append_headers(sheet, rows)
            width = max((max(cells) for cells in rows.values()), default=0)
            result.append(
                {
                    "sheet": sheet.title,
                    "used_rows": len(rows),
                    "used_columns": width,
                    "header_row": min(rows, default=None),
                    "append_start": headers[0] + 1 if headers else None,
                    "headers": [
                        {"column": get_column_letter(column), "label": str(value)[:120]}
                        for column, value in sorted(rows[min(rows)].items())[:40]
                    ]
                    if rows
                    else [],
                }
            )
        return result
    finally:
        book.close()


def parse(path: Path) -> list[dict]:
    """Produce stable block addresses for source citations and template patching."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError("仅支持 .txt、.md、.docx、.xlsx 格式")
    if suffix in {".docx", ".xlsx"}:
        with ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError("文档解压后体积超过 100MB 上限")
    blocks = []

    def add(address, text):
        blocks.append({"address": address, "text": str(text) if text is not None else ""})
        if len(blocks) > (200000 if suffix == ".xlsx" else MAX_BLOCKS):
            raise ValueError("文档内容过长，超出解析上限")

    if suffix in {".md", ".txt"}:
        text, _ = _read_text(path)
        for index, line in enumerate(text.splitlines()):
            # Long paragraphs remain addressable in bounded chunks.
            for start in range(0, max(1, len(line)), 2000):
                add(f"line:{index}/offset:{start}", line[start : start + 2000])
    elif suffix == ".docx":
        doc = Document(path)
        for i, paragraph in enumerate(doc.paragraphs):
            add(f"paragraph:{i}", paragraph.text)
        for ti, table in enumerate(doc.tables):
            seen = set()
            for ri, row in enumerate(table.rows):
                for ci, cell in enumerate(row.cells):
                    if cell._tc in seen:
                        continue
                    seen.add(cell._tc)
                    add(f"table:{ti}/row:{ri}/cell:{ci}", cell.text)
    else:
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
    if sum(len(b["text"]) for b in blocks) > (4 * MAX_TEXT if suffix == ".xlsx" else MAX_TEXT):
        raise ValueError("文档字数超出解析上限")
    return blocks


def writable(text: str) -> bool:
    return not text.strip() or bool(re.fullmatch(r"\s*\{\{[^{}]+\}\}\s*", text))


def set_text(container, value: str):
    """Retain the first run's formatting while replacing the text content."""
    if container.runs:
        container.runs[0].text = value
        for run in container.runs[1:]:
            run.text = ""
    else:
        container.add_run(value)


def _write_xlsx(source, target, patches, batches, new_columns, column_kinds):
    patches = list(patches)
    book = load_workbook(source)
    try:
        rows_by_sheet = {}
        sheet_bounds = {}
        targets = {}
        appended = defaultdict(set)
        expected_cells = set()
        expected_rows = set()
        planned_cells = set()
        cell_kinds = {}
        for batch in batches:
            title, header_names = batch["sheet"], batch["headers"]
            if title not in book.sheetnames:
                raise ValueError(f"工作表不存在：{title}")
            sheet = book[title]
            if title not in rows_by_sheet:
                rows_by_sheet[title] = _populated_rows(sheet)
            rows = rows_by_sheet[title]
            header_row = batch["header_row"]
            labels = rows.get(header_row, {})
            columns = []
            for label in header_names:
                matches = [column for column, value in labels.items() if value == label]
                if not matches and label in new_columns and labels:
                    right_edge = max(max(cells) for cells in rows.values())
                    right_edge = max(
                        [right_edge, *(area.max_col for area in sheet.merged_cells.ranges)]
                    )
                    if right_edge >= EXCEL_COLUMNS:
                        raise ValueError("无法增加列，已达 Excel 列上限")
                    added = right_edge + 1
                    sheet.cell(header_row, added, label).data_type = "s"
                    labels[added] = label
                    matches = [added]
                if len(matches) != 1:
                    raise ValueError(f"列名不存在或不唯一：{title}!{label}")
                columns.append(get_column_letter(matches[0]))
            header = _append_headers(sheet, rows)
            required = [get_column_letter(column) for column in header[1]] if header else columns
            for row, record in enumerate(batch["rows"], batch["start_row"]):
                if row <= header_row or row > EXCEL_ROWS or len(record["values"]) != len(columns):
                    raise ValueError(f"行号或列数与表头不匹配：{title}!{row}")
                if not any(value is not None and value != "" for value in record["values"]):
                    raise ValueError(f"整行无可写值：{title}!{row}")
                expected_rows.add((title, row))
                expected_cells.update(f"{title}!{column}{row}" for column in required)
                for label, column, value in zip(
                    header_names, columns, record["values"], strict=True
                ):
                    address = f"{title}!{column}{row}"
                    if address in planned_cells:
                        raise ValueError(f"重复写入位置：{address}")
                    planned_cells.add(address)
                    if value is not None and value != "":
                        if label in column_kinds:
                            cell_kinds[address] = column_kinds[label]
                        patches.append(
                            {
                                "address": address,
                                "value": value,
                                "sources": record["sources"],
                            }
                        )
        for patch in patches:
            address = patch["address"]
            if address in targets:
                raise ValueError(f"重复写入位置：{address}")
            title, sep, coordinate = address.rpartition("!")
            if (
                not sep
                or title not in book.sheetnames
                or not re.fullmatch(r"[A-Z]{1,3}[1-9]\d{0,6}", coordinate)
            ):
                raise ValueError(f"不存在的位置：{address}")
            row, column = coordinate_to_tuple(coordinate)
            if row > EXCEL_ROWS or column > EXCEL_COLUMNS:
                raise ValueError(f"超出 Excel 行列范围：{address}")
            sheet = book[title]
            if title not in rows_by_sheet:
                rows_by_sheet[title] = _populated_rows(sheet)
            if title not in sheet_bounds:
                rows = rows_by_sheet[title]
                sheet_bounds[title] = (
                    max(rows, default=0),
                    max((max(cells) for cells in rows.values()), default=0),
                    _append_headers(sheet, rows),
                )
            last_row, width, header = sheet_bounds[title]
            if row > last_row:
                if header and column in header[1]:
                    appended[title].add(row)
                elif header or (
                    (row, column) not in sheet._cells and (last_row, row, column) != (0, 1, 1)
                ):
                    raise ValueError(f"不存在的位置：{address}")
            elif (row, column) not in sheet._cells and column > width:
                raise ValueError(f"不存在的位置：{address}")
            cell = sheet.cell(row, column)
            if (
                isinstance(cell, MergedCell)
                or cell.data_type == "f"
                or (cell.value is not None and not writable(str(cell.value)))
            ):
                raise ValueError(f"位置包含原有内容或为合并从属单元格，禁止覆盖：{address}")
            value = patch["value"]
            kind = cell_kinds.get(address)
            if kind == "date":
                try:
                    value = datetime.combine(
                        date.fromisoformat(str(value)[:10]), datetime.min.time()
                    )
                except ValueError as exc:
                    raise ValueError(f"日期须用 ISO 格式：{address}") from exc
            elif kind == "number" and type(value) not in (int, float):
                raise ValueError(f"该列须填写数值：{address}")
            elif kind == "text" and not isinstance(value, str):
                raise ValueError(f"该列须填写文本：{address}")
            elif kind == "boolean" and type(value) is not bool:
                raise ValueError(f"该列须填写布尔值：{address}")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"数值无效：{address}")
            targets[address] = cell, value
        for title, rows in appended.items():
            header_row = next(iter(rows_by_sheet[title]))
            if min(rows) != header_row + 1 or len(rows) != max(rows) - header_row:
                raise ValueError(f"追加行必须紧接表头且连续：{title}")
        for cell, value in targets.values():
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"
            elif isinstance(value, datetime):
                cell.number_format = "yyyy-mm-dd"
        book.save(target)
    finally:
        book.close()

    verified = load_workbook(target)
    try:
        for address, (cell, value) in targets.items():
            written = verified[cell.parent.title][cell.coordinate]
            # Excel may round floating point representations during serialization.
            same = (
                isinstance(written.value, (int, float))
                and math.isclose(written.value, value, rel_tol=1e-12)
                if type(value) is float
                else written.value == value
            )
            if not same or (isinstance(value, str) and written.data_type != "s"):
                raise ValueError(f"写入表格失败：{address}")
    finally:
        verified.close()
    if batches:
        written_rows = {(cell.parent.title, cell.row) for cell, _ in targets.values()}
        if written_rows != expected_rows:
            raise ValueError("写入行与计划不一致")
        return patches, {
            "expected_rows": len(expected_rows),
            "written_rows": len(written_rows),
            "expected_cells": len(expected_cells),
            "written_cells": len(targets),
            "missing_rate": (len(expected_cells) - len(targets)) / len(expected_cells),
        }
    return patches, None


def write_patches(
    source: Path,
    target: Path,
    patches: list[dict],
    *,
    batches=(),
    new_columns=(),
    column_kinds=None,
):
    """Only blank/placeholder slots are writable; static labels and formulas are protected."""
    if source.suffix == ".xlsx":
        return _write_xlsx(source, target, patches, batches, new_columns, column_kinds or {})
    if source.suffix in {".txt", ".md"} and not batches:
        return _write_text_form(source, target, patches)
    if source.suffix != ".docx" or batches:
        raise ValueError("按行填写支持 Excel，空字段填写支持 Word、Excel 和文本")
    blocks = {b["address"]: b["text"] for b in parse(source)}
    seen = set()
    for patch in patches:
        address = patch["address"]
        if address in seen:
            raise ValueError(f"重复写入位置：{address}")
        seen.add(address)
        if address not in blocks:
            raise ValueError(f"不存在的位置：{address}")
        if not writable(blocks[address]):
            raise ValueError(f"位置包含原有内容，禁止覆盖：{address}")
    doc = Document(source)
    for patch in patches:
        address, value = patch["address"], str(patch["value"])
        if address.startswith("paragraph:"):
            set_text(doc.paragraphs[int(address.split(":")[1])], value)
        else:
            ti, ri, ci = [int(part.split(":")[1]) for part in address.split("/")]
            cell = doc.tables[ti].rows[ri].cells[ci]
            set_text(cell.paragraphs[0], value)
            for paragraph in cell.paragraphs[1:]:
                set_text(paragraph, "")
    doc.save(target)
    actual = {b["address"]: b["text"] for b in parse(target)}
    for patch in patches:
        if actual.get(patch["address"]) != str(patch["value"]):
            raise ValueError(f"写入表格失败：{patch['address']}")
    return patches, None
