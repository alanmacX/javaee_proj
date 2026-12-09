import re
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter

from folio.documents.xlsx_read import (
    EXCEL_ADDR_RE,
    EXCEL_COLUMNS,
    EXCEL_COMPACT_ROW_RE,
    read_xlsx_rows,
)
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


def _index_blocks_for_sheet(blocks: list[dict], sheet_name: str):
    """Build sheet row/address maps directly from cached document blocks."""
    rows: dict[int, dict[int, dict]] = {}
    compact: dict[int, str] = {}
    block_addresses: set[str] = set()
    known_sheets: set[str] = set()
    for block in blocks:
        address = block["address"]
        block_addresses.add(address)
        sheet, sep, coord = address.rpartition("!")
        if not sep:
            continue
        known_sheets.add(sheet)
        if sheet != sheet_name:
            continue
        if match := EXCEL_COMPACT_ROW_RE.fullmatch(coord):
            row_num = int(match[1])
            compact[row_num] = address
            row_cells = rows.setdefault(row_num, {})
            for cell in block.get("cells") or ():
                cell_coord = cell["address"].rpartition("!")[2]
                col_letters = re.sub(r"\d+$", "", cell_coord)
                if col_letters:
                    row_cells[column_index_from_string(col_letters)] = cell
        elif cell_match := EXCEL_ADDR_RE.fullmatch(address):
            row_num = int(cell_match["row"])
            col_num = column_index_from_string(cell_match["col"].upper())
            if block.get("raw_value") is not None or block.get("display_text"):
                rows.setdefault(row_num, {})[col_num] = block
    return rows, compact, block_addresses, known_sheets


def read_source_rows(
    store: Store,
    workspace: str,
    source: SourceRange,
    *,
    target_id: str,
    sheet_cache: dict | None = None,
) -> list[TableRow]:
    doc = store.document(workspace, source.document_id)
    path = Path(doc["path"])
    if doc["role"] != "source" or path.suffix != ".xlsx" or source.document_id == target_id:
        raise ValueError("行批次来源区域须位于目标表单之外的 Excel 资料")
    columns = _columns(source.columns)
    cache_key = (source.document_id, source.sheet)
    if sheet_cache is not None and cache_key in sheet_cache:
        rows, compact, block_addresses, known_sheets = sheet_cache[cache_key]
    else:
        rows, compact, block_addresses, known_sheets = _index_blocks_for_sheet(
            doc["blocks"], source.sheet
        )
        if source.sheet not in known_sheets:
            book = load_workbook(path, read_only=True)
            try:
                if source.sheet not in book.sheetnames:
                    raise ValueError(f"来源工作表不存在：{source.sheet}")
                rows, _ = read_xlsx_rows(
                    book[source.sheet],
                    with_metadata=True,
                    min_row=source.start_row,
                    max_row=source.end_row,
                )
            finally:
                book.close()
        if sheet_cache is not None:
            sheet_cache[cache_key] = (rows, compact, block_addresses, known_sheets)

    output = []
    for number in range(source.start_row, source.end_row + 1):
        values, citations, cell_sources = [], [], {}
        for index, column in enumerate(columns):
            cell = rows.get(number, {}).get(column)
            if column is None or cell is None:
                values.append(None)
                continue
            coordinate = f"{get_column_letter(column)}{number}"
            if cell.get("cell_type") in {"f", "array_result"}:
                raise ValueError(
                    f"来源区域包含公式，缓存未经重算核验；请引用基础数据或重算结果值：{coordinate}"
                )
            raw = cell.get("raw_value")
            displayed = cell.get("display_text", "")
            value = raw if source.value_mode == "raw" or displayed == str(raw) else displayed
            values.append(value)
            address = f"{source.sheet}!{coordinate}"
            quote = str(raw) if source.value_mode == "raw" else displayed
            if address not in block_addresses and number in compact:
                address, quote = compact[number], f"{get_column_letter(column)}: {quote}"
            if not quote or len(quote) > 2000 or address not in block_addresses:
                raise ValueError(f"无法核对来源单元格：{coordinate}")
            citation = Citation(
                document_id=source.document_id,
                address=address,
                quote=quote,
                value_mode=source.value_mode,
            )
            citations.append(citation)
            cell_sources[index] = [citation]
        if not citations:
            raise ValueError(f"来源行没有可核实的值：{source.sheet}!{number}")
        output.append(TableRow(values=values, sources=citations, cell_sources=cell_sources))
    return output
