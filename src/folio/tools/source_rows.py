import re
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from folio.documents.xlsx_read import EXCEL_COLUMNS
from folio.store import Store
from folio.tools.models import Citation, SourceRange, TableRow


def _columns(names):
    indexes = []
    for name in names:
        if name is None:
            indexes.append(None)
            continue
        if not re.fullmatch(r"[A-Z]{1,3}", name.upper()):
            raise ValueError(f"无效的来源列：{name}")
        index = column_index_from_string(name)
        if index > EXCEL_COLUMNS:
            raise ValueError(f"来源列超出 Excel 范围：{name}")
        indexes.append(index)
    if not any(indexes):
        raise ValueError("至少指定一列来源")
    return indexes


def read_source_rows(
    store: Store, workspace: str, source: SourceRange, *, target_id: str
) -> list[TableRow]:
    doc = store.document(workspace, source.document_id)
    path = Path(doc["path"])
    if doc["role"] != "source" or path.suffix != ".xlsx" or source.document_id == target_id:
        raise ValueError("行批次来源区域须位于目标表单之外的 Excel 资料")
    columns = _columns(source.columns)
    left, right = min(col for col in columns if col), max(col for col in columns if col)
    blocks = {block["address"]: block["text"] for block in doc["blocks"]}
    compact = {}
    for address in blocks:
        sheet, _, coordinates = address.rpartition("!")
        if sheet == source.sheet and (match := re.fullmatch(r"A(\d+):[A-Z]+\d+", coordinates)):
            compact[int(match[1])] = address
    book = load_workbook(path, read_only=True)
    try:
        if source.sheet not in book.sheetnames:
            raise ValueError(f"来源工作表不存在：{source.sheet}")
        sheet = book[source.sheet]
        sheet.reset_dimensions()
        rows = []
        for number, cells in enumerate(
            sheet.iter_rows(
                min_row=source.start_row,
                max_row=source.end_row,
                min_col=left,
                max_col=right,
            ),
            source.start_row,
        ):
            values, citations, cell_sources = [], [], {}
            for index, column in enumerate(columns):
                cell = None if column is None else cells[column - left]
                if cell is None or cell.value is None or cell.value == "":
                    values.append(None)
                    continue
                if cell.data_type == "f":
                    raise ValueError(
                        f"来源区域包含公式，请明确提交其可核实的结果：{cell.coordinate}"
                    )
                raw = cell.value
                value = raw if type(raw) in (str, int, float, bool) else str(raw)
                values.append(value)
                address = f"{source.sheet}!{get_column_letter(column)}{number}"
                quote = str(raw)
                if address not in blocks and number in compact:
                    address, quote = compact[number], f"{get_column_letter(column)}: {quote}"
                if not quote or len(quote) > 2000 or quote not in blocks.get(address, ""):
                    raise ValueError(f"无法核对来源单元格：{address}")
                citation = Citation(document_id=source.document_id, address=address, quote=quote)
                citations.append(citation)
                cell_sources[index] = [citation]
            if not citations:
                raise ValueError(f"来源行没有可核实的值：{source.sheet}!{number}")
            rows.append(TableRow(values=values, sources=citations, cell_sources=cell_sources))
        if len(rows) != source.end_row - source.start_row + 1:
            raise ValueError("来源区域超出工作表实际行数")
        return rows
    finally:
        book.close()
