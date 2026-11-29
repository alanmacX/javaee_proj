import re
from collections import Counter
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from folio.documents import set_text, writable

_TIME = re.compile(
    r"(?<!\d)(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?[ T]?\s*"
    r"(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(?!\d)"
)
_MAX_ROWS = 1_000


def _header(value):
    return "".join(str(value).casefold().split()) if value is not None else ""


def _timestamp(value):
    if isinstance(value, datetime):
        return (value.year, value.month, value.day, value.hour, value.minute, value.second)
    if isinstance(value, str) and (match := _TIME.search(value)):
        return tuple(int(part or 0) for part in match.groups())
    return None


def word_tables(document):
    context = ""
    result = []
    index = 0
    for element in document.iter_inner_content():
        if isinstance(element, Paragraph) and element.text.strip():
            context = element.text.strip()
        elif isinstance(element, Table):
            matrix = [row.cells for row in element.rows]
            headers = [cell.text.strip() for cell in matrix[0]] if matrix else []
            cells = [cell for row in matrix for cell in row]
            keys = [_header(header) for header in headers]
            clean = (
                bool(keys and all(keys) and len(set(keys)) == len(keys))
                and all(len(row) == len(keys) for row in matrix)
                and len({cell._tc for cell in cells}) == len(cells)
                and all(not writable(header) for header in headers)
                and all(writable(cell.text) for row in matrix[1:] for cell in row)
            )
            result.append(
                {
                    "table": index,
                    "headers": headers,
                    "data_rows": max(0, len(matrix) - 1),
                    "context": context,
                    "fillable": clean,
                }
            )
            context = ""
            index += 1
    return result


def _sheet_values(sheet):
    # Some producers declare A1 as the entire worksheet despite having data below it.
    sheet.reset_dimensions()
    return sheet.values


def matching_sheets(path: Path, tables: list[dict]):
    required = {_header(value) for table in tables for value in table["headers"]}
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        result = []
        for sheet in book:
            headers = Counter(map(_header, next(_sheet_values(sheet), ())))
            if all(headers[key] == 1 for key in required):
                result.append(sheet.title)
        return result
    finally:
        book.close()


def _mapped_word_rows(headers, rows, tables, mappings):
    lookup = Counter(headers)
    seen = set()
    result = []
    for plan in mappings:
        table = plan["table"]
        if table in seen or not 0 <= table < len(tables) or not tables[table]["fillable"]:
            raise ValueError(f"Word 表格不能填写或重复指定：{table}")
        seen.add(table)
        names = list(map(_header, plan["columns"]))
        filters = {_header(name): value for name, value in plan["filters"].items()}
        if len(names) != len(tables[table]["headers"]):
            raise ValueError("映射列数须与目标 Word 表头一致")
        if not all(lookup[name] == 1 for name in [*names, *filters]):
            raise ValueError("映射或筛选使用了不存在或重复的 Excel 列名")
        projected = [headers.index(name) for name in names]
        criteria = [(headers.index(name), value) for name, value in filters.items()]
        selected = []
        for index, row in rows:
            if all(
                str(row[column]).strip() == str(value).strip()
                or ((date := _timestamp(value)) is not None and _timestamp(row[column]) == date)
                for column, value in criteria
            ):
                selected.append((index, tuple(row[column] for column in projected)))
        expected = plan["expected_rows"]
        if not selected or (expected is not None and len(selected) != expected):
            raise ValueError(f"第 {table + 1} 张表匹配 {len(selected)} 行，请核对筛选条件和行数")
        result.append(
            {
                "table": table,
                "rows": selected,
                "columns": [get_column_letter(column + 1) for column in projected],
            }
        )
    if sum(len(batch["rows"]) for batch in result) > _MAX_ROWS:
        raise ValueError(f"每次最多写入 {_MAX_ROWS} 行")
    return result


def match_word_rows(path: Path, sheet_name: str, tables: list[dict], mappings=()):
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        values = _sheet_values(book[sheet_name])
        headers = list(map(_header, next(values, ())))
        rows = [
            (index, tuple(row) + (None,) * max(0, len(headers) - len(row)))
            for index, row in enumerate(values, 2)
            if any(value is not None for value in row)
        ]
    finally:
        book.close()

    if mappings:
        return _mapped_word_rows(headers, rows, tables, mappings)
    columns = [[headers.index(_header(value)) for value in table["headers"]] for table in tables]
    shared = set.intersection(*(set(group) for group in columns))
    # The opening sentence supplies the table scope. Later commentary can compare
    # the current group with other groups that have their own tables.
    contexts = [re.split(r"[。；;!?！？\n]", table["context"], maxsplit=1)[0] for table in tables]
    dates = [_timestamp(context) for context in contexts]
    dimensions = []
    for column in sorted(shared):
        text_values = {
            value
            for _, row in rows
            if isinstance(value := row[column], str)
            and 2 <= len(value) <= 100
            and any(char.isalpha() for char in value)
        }
        found = [set(value for value in text_values if value in context) for context in contexts]
        if all(len(group) == 1 for group in found):
            labels = [next(iter(group)) for group in found]
            if len(set(labels)) == len(tables):
                dimensions.append((column, labels))
    if len(tables) > 1 and not dimensions:
        return None
    if any(dates) and not all(dates):
        return None

    # Apply all exact category matches, then identify one unambiguous time column.
    grouped = [
        [
            (index, row)
            for index, row in rows
            if all(row[column] == labels[i] for column, labels in dimensions)
        ]
        for i in range(len(tables))
    ]
    if all(dates):
        matched_dates = []
        for column in range(len(headers)):
            result = [
                [(index, row) for index, row in group if _timestamp(row[column]) == date]
                for group, date in zip(grouped, dates, strict=True)
            ]
            if all(result):
                matched_dates.append(result)
        if len(matched_dates) != 1:
            return None
        grouped = matched_dates[0]
    if not all(grouped) or sum(map(len, grouped)) > _MAX_ROWS:
        return None
    # With no scope in the template, only transfer a full, exactly sized dataset.
    if not dimensions and not any(dates) and len(grouped[0]) != tables[0]["data_rows"]:
        return None
    seen = set()
    result = []
    for table, projected, group in zip(tables, columns, grouped, strict=True):
        if any(index in seen for index, _ in group):
            return None
        seen.update(index for index, _ in group)
        result.append(
            {
                "table": table["table"],
                "rows": [
                    (index, tuple(row[column] for column in projected)) for index, row in group
                ],
                "columns": [get_column_letter(column + 1) for column in projected],
            }
        )
    return result


def write_word_rows(source: Path, target: Path, batches: list[dict]):
    doc = Document(source)
    tables = word_tables(doc)
    appended = 0
    for batch in batches:
        index = batch["table"]
        table = doc.tables[index]
        if not tables[index]["fillable"]:
            raise ValueError(f"第 {index + 1} 张表存在固定数据或合并单元格")
        original = len(table.rows) - 1
        count = len(batch["rows"])
        for _ in range(max(0, count - original)):
            if original:
                table._tbl.append(deepcopy(table.rows[-1]._tr))
            else:
                table.add_row()
            appended += 1
        for target_row, (_, values) in zip(list(table.rows)[1:], batch["rows"], strict=False):
            for cell, value in zip(target_row.cells, values, strict=True):
                if value is not None:
                    set_text(cell.paragraphs[0], str(value))
                    for paragraph in cell.paragraphs[1:]:
                        set_text(paragraph, "")
    doc.save(target)
    verified = Document(target)
    for batch in batches:
        index = batch["table"]
        table = verified.tables[index]
        for row, (_, values) in zip(list(table.rows)[1:], batch["rows"], strict=False):
            for cell, value in zip(row.cells, values, strict=True):
                if value is not None and cell.text != str(value):
                    raise ValueError(f"第 {index + 1} 张表写入校验失败")
        if len(table.rows) != max(tables[index]["data_rows"], len(batch["rows"])) + 1:
            raise ValueError(f"第 {index + 1} 张表行数校验失败")
    return appended
