import re
from copy import copy
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import coordinate_to_tuple, get_column_letter

SUPPORTED = {".txt", ".md", ".docx", ".xlsx"}
MAX_BLOCKS = 30000
MAX_TEXT = 5_000_000

PLACEHOLDER_FULL_RE = re.compile(
    r"^\s*(?:"
    r"\{\{[^{}]+\}\}"
    r"|\{[^{}\n]{1,30}\}"
    r"|【\s*(?:待填|请填写|在此填写|必填)[^】]*】"
    r"|（\s*(?:待填|请填写|在此填写|必填)[^）]*）"
    r"|\(\s*(?:待填|请填写|在此填写|必填)[^)]*\)"
    r"|(?P<under>[_＿—\-]{2,})"
    r"|(?:待填写|待填|请填写|在此输入)"
    r")\s*$"
)
INLINE_MUSTACHE_RE = re.compile(r"\{\{[^{}]+\}\}")
INLINE_UNDERLINE_RE = re.compile(r"[_＿]{3,}")
EXCEL_ADDR_RE = re.compile(r"^(?P<sheet>.+)!\$?(?P<col>[A-Za-z]{1,3})\$?(?P<row>\d+)$")
WORD_CELL_ADDR_RE = re.compile(r"^table:(?P<ti>\d+)/row:(?P<ri>\d+)/cell:(?P<ci>\d+)$")


def _parse_docx_table(table, prefix: str, add):
    seen = set()
    for ri, row in enumerate(table.rows):
        for ci, cell in enumerate(row.cells):
            if cell._tc in seen:
                continue
            seen.add(cell._tc)
            addr = f"{prefix}/row:{ri}/cell:{ci}"
            text = "\n".join(p.text for p in cell.paragraphs).strip()
            add(addr, text if text else cell.text)
            for sti, sub in enumerate(cell.tables):
                _parse_docx_table(sub, f"{addr}/subtable:{sti}", add)


def parse(path: Path) -> list[dict]:
    """Produce stable block addresses for source citations and template patching."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError("仅支持 .txt、.md、.docx、.xlsx 格式")
    if suffix in {".docx", ".xlsx"}:
        with ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError("文档解压后体积超过 100MB 上限")
    blocks: list[dict] = []

    def add(address: str, text):
        blocks.append({"address": address, "text": str(text) if text is not None else ""})
        if len(blocks) > MAX_BLOCKS:
            raise ValueError("文档内容过长，超出解析上限")

    if suffix in {".md", ".txt"}:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
        for index, line in enumerate(text.splitlines()):
            for start in range(0, max(1, len(line)), 2000):
                add(f"line:{index}/offset:{start}", line[start : start + 2000])
    elif suffix == ".docx":
        doc = Document(path)
        seen_hf: set[str] = set()
        for si, section in enumerate(doc.sections):
            for kind, part in [("header", section.header), ("footer", section.footer)]:
                if part is None or part.is_linked_to_previous:
                    continue
                for pi, paragraph in enumerate(part.paragraphs):
                    value = paragraph.text.strip()
                    if value and value not in seen_hf:
                        seen_hf.add(value)
                        add(f"{kind}:{si}/paragraph:{pi}", paragraph.text)
        for i, paragraph in enumerate(doc.paragraphs):
            add(f"paragraph:{i}", paragraph.text)
        for ti, table in enumerate(doc.tables):
            _parse_docx_table(table, f"table:{ti}", add)
    else:
        book = load_workbook(path, data_only=False)
        try:
            for sheet in book:
                if sheet.max_row * sheet.max_column > MAX_BLOCKS:
                    raise ValueError("Excel 表格行列过多，请删减空白或无关行列后再试")
                for row in sheet:
                    for cell in row:
                        if not isinstance(cell, MergedCell):
                            add(f"{sheet.title}!{cell.coordinate}", cell.value)
        finally:
            book.close()
    if sum(len(b["text"]) for b in blocks) > MAX_TEXT:
        raise ValueError("文档字数超出解析上限")
    return blocks


def infer_field_type(label: str, value: object) -> str:
    """Recognize semantic data types across heterogeneous extracted/filled values."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    text = str(value).strip()
    name = label.strip().lower()
    if not text:
        return "text"
    if re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text) or re.fullmatch(
        r"(?:\+?86[-\s]?)?1[3-9]\d{9}", text
    ):
        return "contact"
    if any(k in name for k in ("电话", "手机", "邮箱", "联系方式", "tel", "email", "phone")):
        return "contact"
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?%?", text) and not any(
        k in name for k in ("学号", "编号", "工号", "邮编", "证书", "代码", "电话", "手机")
    ):
        return "number"
    if re.fullmatch(
        r"[-+]?\d[\d,]*(?:\.\d+)?\s*(?:元|万元|学时|学分|分|篇|项|人|%)?", text
    ) and any(
        k in name
        for k in ("金额", "经费", "预算", "成绩", "绩点", "gpa", "学时", "学分", "数量", "得分")
    ):
        return "number"
    if re.search(r"\d{4}\s*[年./-]\s*\d{1,2}", text) or any(
        k in name for k in ("日期", "时间", "年月", "周期", "期限", "date")
    ):
        return "date"
    if any(k in name for k in ("学号", "编号", "工号", "证书", "代码", "id")) or re.fullmatch(
        r"[A-Za-z0-9_-]{6,32}", text
    ):
        return "identifier"
    return "text"


def classify_document(name: str, role: str, blocks: list[dict]) -> dict:
    """Automatically classify document category, contained data types, and structural summary."""
    suffix = Path(name).suffix.lower()
    joined = (name + "\n" + "\n".join(b["text"] for b in blocks[:250] if b["text"])).lower()

    data_types: list[str] = []
    has_table = any(
        b["address"].startswith("table:") or "!" in b["address"] for b in blocks
    )
    has_paragraph = any(
        b["address"].startswith(("paragraph:", "line:")) and len(b["text"].strip()) >= 20
        for b in blocks
    )
    if has_table:
        data_types.append("表格结构")
    if has_paragraph:
        data_types.append("段落文本")
    if re.search(r"\d{4}\s*[年./-]\s*\d{1,2}", joined):
        data_types.append("日期时间")
    if re.search(r"(?:1[3-9]\d{9}|[\w.+-]+@[\w-]+\.[\w.-]+)", joined):
        data_types.append("联系方式")
    if re.search(r"(?:\d+(?:\.\d+)?\s*(?:元|万元|学分|学时|分|%))", joined):
        data_types.append("数值指标")
    if re.search(r"(?:学号|项目编号|证书编号|工号)[：:\s]*[a-z0-9_-]{4,}", joined):
        data_types.append("编号标识")
    if not data_types:
        data_types.append("基础文本")

    name_low = name.lower()
    body_low = "\n".join(b["text"] for b in blocks[:250] if b["text"]).lower()

    if role == "template":
        if any(k in joined for k in ("汇总", "统计", "清单", "台账", "名册")):
            doc_type = "汇总模板"
        elif any(k in joined for k in ("申报", "立项", "结题", "验收", "报名", "登记")):
            doc_type = "申报模板"
        else:
            doc_type = "表格模板"
    elif "补充资料" in name or "补充说明" in name:
        doc_type = "补充资料"
    else:
        categories = [
            (
                "课程成绩",
                ("成绩", "课程", "学分", "学时", "绩点", "均分", "实训", "培训"),
            ),
            (
                "竞赛成果",
                ("竞赛", "获奖", "蓝桥杯", "计算机设计", "奖项", "软著", "著作权", "专利"),
            ),
            (
                "项目资料",
                ("大创", "创新创业", "立项", "结题", "进展", "课题", "项目"),
            ),
            (
                "成员信息",
                ("简历", "个人", "成员", "通讯录", "联系方式", "分工"),
            ),
            (
                "通知说明",
                ("通知", "办法", "规则", "指南", "要求"),
            ),
        ]
        scored = [
            (
                sum(4 for k in keys if k in name_low)
                + sum(1 for k in keys if k in body_low),
                label,
            )
            for label, keys in categories
        ]
        best_score, best_label = max(scored, key=lambda item: item[0])
        doc_type = best_label if best_score > 0 else "文档"

    if suffix == ".xlsx":
        sheets = sorted({b["address"].split("!", 1)[0] for b in blocks if "!" in b["address"]})
        summary = f"Excel 工作簿 · {len(sheets)} 张工作表 · {len(blocks)} 个单元格"
    elif suffix == ".docx":
        p_count = sum(
            1 for b in blocks if b["address"].startswith("paragraph:") and b["text"].strip()
        )
        t_ids = {
            b["address"].split("/", 1)[0] for b in blocks if b["address"].startswith("table:")
        }
        summary = f"Word 文档 · {p_count} 段正文" + (
            f" · {len(t_ids)} 张表格" if t_ids else ""
        )
    else:
        non_empty = sum(1 for b in blocks if b["text"].strip())
        kind = "Markdown 文档" if suffix == ".md" else "纯文本文档"
        summary = f"{kind} · {non_empty} 行有效内容"

    return {
        "doc_type": doc_type,
        "data_types": data_types,
        "summary": summary,
    }


def writable(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return True
    if s.startswith("="):
        return False
    return bool(PLACEHOLDER_FULL_RE.match(s))


def resolve_patch_text(original: str, value: object, placeholder: str = "") -> str:
    """Compute final cell/paragraph text for blank slots, full placeholders, or inline slots."""
    val_str = str(value)
    if writable(original):
        return val_str
    if (original or "").lstrip().startswith("="):
        raise ValueError("位置包含原有公式，禁止覆盖")
    if placeholder:
        token = placeholder.strip()
        if not (
            PLACEHOLDER_FULL_RE.match(token)
            or INLINE_MUSTACHE_RE.fullmatch(token)
            or INLINE_UNDERLINE_RE.fullmatch(token)
        ):
            raise ValueError("仅允许替换模板占位符或下划线空白区")
        if token not in original:
            raise ValueError(f"未在目标位置找到占位符：{token}")
        return original.replace(token, val_str, 1)
    mustaches = INLINE_MUSTACHE_RE.findall(original)
    if len(mustaches) == 1:
        prefix = original.split(mustaches[0], 1)[0]
        if prefix and val_str.startswith(prefix):
            return val_str
        return original.replace(mustaches[0], val_str, 1)
    underlines = INLINE_UNDERLINE_RE.findall(original)
    if len(underlines) == 1:
        return original.replace(underlines[0], val_str, 1)
    raise ValueError("位置包含原有内容，禁止覆盖")


def set_text(container, value: str):
    """Retain the first run's formatting while replacing the text content."""
    if container.runs:
        container.runs[0].text = value
        for run in container.runs[1:]:
            run.text = ""
    else:
        container.add_run(value)


def set_east_asia_font(run, font_name: str):
    """Set both ASCII and East Asian font names so Chinese characters render properly in Word."""
    run.font.name = font_name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    rfonts.set(qn("w:ascii"), font_name)
    rfonts.set(qn("w:hAnsi"), font_name)
    rfonts.set(qn("w:eastAsia"), font_name)


def _copy_cell_style(src_cell, dst_cell):
    if src_cell.has_style:
        dst_cell.font = copy(src_cell.font)
        dst_cell.border = copy(src_cell.border)
        dst_cell.fill = copy(src_cell.fill)
        dst_cell.alignment = copy(src_cell.alignment)


def write_patches(source: Path, target: Path, patches: list[dict]):
    """Only blank/placeholder slots (or appended blank table rows) are writable."""
    blocks = {b["address"]: b["text"] for b in parse(source)}
    seen: set[str] = set()

    if source.suffix == ".xlsx":
        book = load_workbook(source)
        try:
            for patch in patches:
                address = patch["address"]
                if address in seen:
                    raise ValueError(f"重复写入位置：{address}")
                seen.add(address)
                match = EXCEL_ADDR_RE.match(address)
                if not match:
                    raise ValueError(f"不存在的位置：{address}")
                sheet_name = match.group("sheet")
                if sheet_name not in book.sheetnames:
                    raise ValueError(f"不存在的位置：{address}")
                sheet = book[sheet_name]
                coord = f"{match.group('col').upper()}{int(match.group('row'))}"
                row_idx, col_idx = coordinate_to_tuple(coord)
                if not (1 <= row_idx <= 2000 and 1 <= col_idx <= 100):
                    raise ValueError(f"单元格坐标超出合理范围：{address}")
                canonical = f"{sheet_name}!{coord}"
                slot = sheet[coord]
                if isinstance(slot, MergedCell):
                    raise ValueError(f"合并单元格请写入左上角主格：{address}")
                existing = blocks.get(
                    canonical,
                    "" if slot.value is None else str(slot.value),
                )
                try:
                    resolved = resolve_patch_text(
                        existing, patch["value"], patch.get("placeholder", "")
                    )
                except ValueError as exc:
                    raise ValueError(f"{exc}：{address}") from exc

                # Copy row style when extending a multi-row roster below existing template rows
                if canonical not in blocks and row_idx > 2:
                    above = sheet.cell(row=row_idx - 1, column=col_idx)
                    if not isinstance(above, MergedCell):
                        _copy_cell_style(above, slot)

                raw_val = patch["value"]
                if writable(existing) and isinstance(raw_val, (int, float)) and not isinstance(
                    raw_val, bool
                ):
                    slot.value = raw_val
                else:
                    slot.value = resolved if not writable(existing) else raw_val
                    if isinstance(slot.value, str):
                        slot.data_type = "s"
            book.save(target)
        finally:
            book.close()
    elif source.suffix == ".docx":
        doc = Document(source)
        resolved_map: dict[str, str] = {}
        for patch in patches:
            address = patch["address"]
            if address in seen:
                raise ValueError(f"重复写入位置：{address}")
            seen.add(address)
            cell_match = WORD_CELL_ADDR_RE.match(address)
            if address in blocks:
                existing = blocks[address]
            elif cell_match:
                ti = int(cell_match.group("ti"))
                ri = int(cell_match.group("ri"))
                ci = int(cell_match.group("ci"))
                if not (0 <= ti < len(doc.tables)):
                    raise ValueError(f"不存在的位置：{address}")
                table = doc.tables[ti]
                if not (0 <= ci < len(table.columns)) or ri > len(table.rows) + 100:
                    raise ValueError(f"不存在的位置：{address}")
                # Allow appending rows if the last existing row in the table is a blank template row
                last_ri = len(table.rows) - 1
                if last_ri < 0 or not all(
                    writable(blocks.get(f"table:{ti}/row:{last_ri}/cell:{c}", ""))
                    for c in range(len(table.columns))
                ):
                    raise ValueError(f"不存在的位置：{address}")
                while len(table.rows) <= ri:
                    new_row = table.add_row()
                    template_row = table.rows[last_ri]
                    for c_idx, new_cell in enumerate(new_row.cells):
                        src_p = template_row.cells[c_idx].paragraphs[0]
                        dst_p = new_cell.paragraphs[0]
                        dst_p.alignment = src_p.alignment
                        if src_p.runs:
                            dst_run = dst_p.add_run("")
                            dst_run.bold = src_p.runs[0].bold
                            dst_run.italic = src_p.runs[0].italic
                            dst_run.font.size = src_p.runs[0].font.size
                            dst_run.font.name = src_p.runs[0].font.name
                existing = ""
            else:
                raise ValueError(f"不存在的位置：{address}")

            try:
                resolved_map[address] = resolve_patch_text(
                    existing, patch["value"], patch.get("placeholder", "")
                )
            except ValueError as exc:
                raise ValueError(f"{exc}：{address}") from exc

        for patch in patches:
            address = patch["address"]
            value = resolved_map[address]
            if address.startswith("paragraph:"):
                set_text(doc.paragraphs[int(address.split(":")[1])], value)
            else:
                parts = address.split("/")
                cell = doc.tables[int(parts[0].split(":")[1])].rows[
                    int(parts[1].split(":")[1])
                ].cells[int(parts[2].split(":")[1])]
                for idx in range(3, len(parts), 3):
                    cell = cell.tables[int(parts[idx].split(":")[1])].rows[
                        int(parts[idx + 1].split(":")[1])
                    ].cells[int(parts[idx + 2].split(":")[1])]
                set_text(cell.paragraphs[0], value)
                for paragraph in cell.paragraphs[1:]:
                    set_text(paragraph, "")
        doc.save(target)
    else:
        raise ValueError("自动填表仅支持 .docx 和 .xlsx 格式")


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
                if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                    cell.value = raw
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    text = "" if raw is None else str(raw)
                    cell.value = text
                    cell.data_type = "s"
                    cell.alignment = Alignment(
                        horizontal="left", vertical="center", wrap_text=True
                    )
                    max_lines = max(
                        max_lines, text.count("\n") + 1, (_display_width(text) // 36) + 1
                    )
                cell.font = body_font
                cell.border = grid_border
            sheet.row_dimensions[r_offset].height = max(21, min(96, max_lines * 18))

        if notes.strip():
            note_row = len(rows) + 3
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
    else:
        raise ValueError("汇总表生成仅支持 .xlsx 和 .docx 格式")


def apply_paragraph_style(
    p,
    *,
    bold: bool | None = None,
    italic: bool | None = None,
    underline: bool | None = None,
    alignment: str | None = None,
    font_name: str | None = None,
    font_size: float | None = None,
    line_spacing: float | None = None,
    first_line_indent_chars: float | None = None,
):
    if p.text and not p.runs:
        text = p.text
        p.text = ""
        p.add_run(text)
    for run in p.runs:
        if bold is not None:
            run.bold = bold
        if italic is not None:
            run.italic = italic
        if underline is not None:
            run.underline = underline
        if font_name:
            set_east_asia_font(run, font_name)
        if font_size is not None:
            run.font.size = Pt(font_size)
    if alignment is not None:
        options = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }
        if alignment not in options:
            raise ValueError("alignment 支持 left、center、right、justify")
        p.alignment = options[alignment]
    if line_spacing is not None:
        if not 0.8 <= line_spacing <= 60:
            raise ValueError("line_spacing 超出合理范围")
        p.paragraph_format.line_spacing = (
            Pt(line_spacing) if line_spacing >= 8 else float(line_spacing)
        )
    if first_line_indent_chars is not None:
        if not 0 <= first_line_indent_chars <= 8:
            raise ValueError("first_line_indent_chars 需在 0 到 8 之间")
        base_pt = font_size or (
            p.runs[0].font.size.pt if p.runs and p.runs[0].font.size else 12.0
        )
        p.paragraph_format.first_line_indent = (
            Pt(0) if first_line_indent_chars == 0 else Pt(base_pt * first_line_indent_chars)
        )
