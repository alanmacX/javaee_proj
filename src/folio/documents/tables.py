import re
from contextlib import closing
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from folio.documents.word_text import set_east_asia_font
from folio.documents.xlsx_write import same_cell_value


def _display_width(text: str) -> int:
    best = 0
    for line in str(text).splitlines() or [""]:
        best = max(best, sum(2 if ord(ch) > 127 else 1 for ch in line))
    return best


def _shade_docx_cell(cell, hex_color: str):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tc_pr.append(shd)


def generate_summary_table(
    target: Path,
    title: str,
    columns: list[str],
    rows: list[list[object]],
    sheet_name: str = "汇总表",
    notes: str = "",
    summary_formulas: dict[int, str] | None = None,
):
    """Create a publication-ready Excel (.xlsx) or Word (.docx) summary table from scratch."""
    if not columns or not rows:
        raise ValueError("汇总表至少需要一列表头和一行数据")
    suffix = target.suffix.lower()
    if suffix == ".xlsx":
        book = Workbook()
        sheet = book.active
        safe_sheet = re.sub(r"[\\/*?:\[\]]", "_", sheet_name.strip())[:31] or "汇总表"
        sheet.title = safe_sheet

        thin = Side(border_style="thin", color="CBD5E1")
        grid_border = Border(left=thin, right=thin, top=thin, bottom=thin)
        title_font = Font(name="PingFang SC", size=14, bold=True, color="1E293B")
        header_font = Font(name="PingFang SC", size=11, bold=True, color="1E293B")
        body_font = Font(name="PingFang SC", size=10.5, color="1E293B")
        note_font = Font(name="PingFang SC", size=9.5, italic=True, color="64748B")
        header_fill = PatternFill(fill_type="solid", fgColor="EDF2F8")
        title_fill = PatternFill(fill_type="solid", fgColor="F8FAFC")

        col_count = len(columns)
        last_col = get_column_letter(col_count)

        # Row 1: Title banner
        sheet["A1"] = title
        sheet["A1"].data_type = "s"
        sheet["A1"].font = title_font
        sheet["A1"].fill = title_fill
        sheet["A1"].alignment = Alignment(horizontal="center", vertical="center")
        if col_count > 1:
            sheet.merge_cells(f"A1:{last_col}1")
        for c in range(1, col_count + 1):
            sheet.cell(row=1, column=c).border = grid_border
        sheet.row_dimensions[1].height = 30

        # Row 2: Column headers
        for c_idx, col_name in enumerate(columns, start=1):
            cell = sheet.cell(row=2, column=c_idx, value=col_name)
            cell.data_type = "s"
            cell.font = header_font
            cell.fill = header_fill
            cell.border = grid_border
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        sheet.row_dimensions[2].height = 24

        # Row 3+: Data rows
        for r_offset, row_values in enumerate(rows, start=3):
            max_lines = 1
            for c_idx in range(1, col_count + 1):
                raw = row_values[c_idx - 1] if c_idx - 1 < len(row_values) else ""
                cell = sheet.cell(row=r_offset, column=c_idx)
                if isinstance(raw, (int, float, datetime)):
                    cell.value = raw
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    text = "" if raw is None else str(raw)
                    cell.value = text
                    cell.data_type = "s"
                    cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                    max_lines = max(
                        max_lines, text.count("\n") + 1, (_display_width(text) // 36) + 1
                    )
                cell.font = body_font
                cell.border = grid_border
            sheet.row_dimensions[r_offset].height = max(21, min(96, max_lines * 18))

        has_summary = bool(summary_formulas)
        if summary_formulas:
            allowed_fns = {"SUM", "AVERAGE", "MAX", "MIN", "COUNT"}
            sum_row = len(rows) + 3
            end_data_row = len(rows) + 2
            for col_idx, fn_name in summary_formulas.items():
                idx = int(col_idx)
                fn_upper = str(fn_name).upper()
                if not 0 <= idx < col_count or fn_upper not in allowed_fns:
                    raise ValueError(f"无效的汇总公式列或函数：{col_idx} -> {fn_name}")
            for c_idx in range(1, col_count + 1):
                cell = sheet.cell(row=sum_row, column=c_idx)
                cell.fill = header_fill
                cell.font = header_font
                cell.border = grid_border
                zero_idx = c_idx - 1
                if zero_idx in summary_formulas or str(zero_idx) in summary_formulas:
                    fn_upper = str(
                        summary_formulas.get(zero_idx) or summary_formulas.get(str(zero_idx))
                    ).upper()
                    col_letter = get_column_letter(c_idx)
                    cell.value = f"={fn_upper}({col_letter}3:{col_letter}{end_data_row})"
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                elif c_idx == 1:
                    cell.value = "合计"
                    cell.data_type = "s"
                    cell.alignment = Alignment(horizontal="center", vertical="center")
            sheet.row_dimensions[sum_row].height = 24

        if notes.strip():
            note_row = len(rows) + (4 if has_summary else 3)
            sheet.cell(row=note_row, column=1, value=f"说明：{notes.strip()}").font = note_font
            if col_count > 1:
                sheet.merge_cells(f"A{note_row}:{last_col}{note_row}")
            sheet.row_dimensions[note_row].height = 22

        for c_idx, col_name in enumerate(columns, start=1):
            widths = [_display_width(col_name) + 4]
            for row_values in rows:
                if c_idx - 1 < len(row_values):
                    widths.append(_display_width(str(row_values[c_idx - 1])) + 4)
            sheet.column_dimensions[get_column_letter(c_idx)].width = max(12, min(46, max(widths)))

        sheet.freeze_panes = "A3"
        book.save(target)
        book.close()
        # Eager loading closes the underlying ZIP stream before validation can fail.
        # A suspended read-only row generator otherwise retains a Windows file handle.
        with closing(load_workbook(target)) as verified:
            written = verified[safe_sheet].iter_rows(
                min_row=3, max_row=2 + len(rows), max_col=col_count
            )
            for index, (cells, values) in enumerate(zip(written, rows, strict=True), 3):
                for column, cell in enumerate(cells):
                    raw = values[column] if column < len(values) else ""
                    expected = "" if raw is None else raw
                    if not same_cell_value(cell, expected):
                        address = f"{safe_sheet}!{get_column_letter(column + 1)}{index}"
                        raise ValueError(
                            f"生成 Excel 汇总表后回读失败：{address}；长编号请使用文本类型"
                        )
    elif suffix == ".docx":
        doc = Document()
        heading = doc.add_paragraph()
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        h_run = heading.add_run(title)
        h_run.bold = True
        h_run.font.size = Pt(16)
        set_east_asia_font(h_run, "黑体")

        table = doc.add_table(rows=1 + len(rows), cols=len(columns))
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER

        for c_idx, col_name in enumerate(columns):
            cell = table.rows[0].cells[c_idx]
            _shade_docx_cell(cell, "EDF2F8")
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run(col_name)
            run.bold = True
            run.font.size = Pt(10.5)
            set_east_asia_font(run, "黑体")

        for r_idx, row_values in enumerate(rows, start=1):
            for c_idx in range(len(columns)):
                raw = row_values[c_idx] if c_idx < len(row_values) else ""
                cell = table.rows[r_idx].cells[c_idx]
                p = cell.paragraphs[0]
                run = p.add_run("" if raw is None else str(raw))
                run.font.size = Pt(10.5)
                set_east_asia_font(run, "宋体")

        if notes.strip():
            note_p = doc.add_paragraph()
            n_run = note_p.add_run(f"说明：{notes.strip()}")
            n_run.font.size = Pt(9.5)
            set_east_asia_font(n_run, "宋体")

        doc.save(target)
        verified = Document(target)
        expected = [[cell.text for cell in row.cells] for row in table.rows]
        if (
            len(verified.tables) != 1
            or [[cell.text for cell in row.cells] for row in verified.tables[0].rows] != expected
            or [paragraph.text for paragraph in verified.paragraphs]
            != [paragraph.text for paragraph in doc.paragraphs]
        ):
            raise ValueError("生成 Word 汇总表后回读失败")
    else:
        raise ValueError("汇总表生成仅支持 .xlsx 和 .docx 格式")
