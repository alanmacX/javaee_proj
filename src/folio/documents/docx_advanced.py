"""Advanced DOCX capabilities: row clone/delete, checkboxes, Track Changes, and rich builder."""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt
from docx.text.paragraph import Paragraph

from folio.documents.docx_media import embed_images_in_docx, verify_embedded_images
from folio.documents.docx_read import can_clone_row, is_table_header, word_targets
from folio.documents.word_text import replace_span, set_east_asia_font, span_runs

_UNCHECKED = ("☐", "□")
_CHECKED = ("☑", "■")
_ALL_BOXES = _UNCHECKED + _CHECKED


def _assert_writable(item, address: str) -> None:
    if not isinstance(item, Paragraph) and is_table_header(item._tc.getparent()):
        raise ValueError(f"位置属于受保护的表头，禁止修改：{address}")
    if item._element.xpath(".//w:fldSimple | .//w:fldChar | .//w:instrText"):
        raise ValueError(f"位置包含 Word 公式或域，禁止修改：{address}")


def _clear_cloned_row(tr) -> None:
    for tc in tr.xpath("./w:tc"):
        paragraphs = tc.xpath("./w:p")
        for extra in paragraphs[1:]:
            tc.remove(extra)
        if paragraphs:
            p = paragraphs[0]
            runs = p.xpath("./w:r")
            for extra_run in runs[1:]:
                p.remove(extra_run)
            if runs:
                for child in list(runs[0]):
                    if child.tag != qn("w:rPr"):
                        runs[0].remove(child)


def clone_table_rows(
    doc: Document,
    table_index: int,
    template_row: int,
    count: int,
    *,
    insert_after_row: int | None = None,
) -> str:
    """Clone a template row (preserving cell formatting/merges) count times."""
    if not 0 <= table_index < len(doc.tables):
        raise ValueError(f"Word 表格索引超出范围：{table_index}")
    table = doc.tables[table_index]
    if not 0 <= template_row < len(table.rows):
        raise ValueError(f"模板行索引超出范围：{template_row}")
    if not 1 <= count <= 200:
        raise ValueError("克隆行数须在 1 到 200 之间")
    src_row = table.rows[template_row]
    if is_table_header(src_row._tr):
        raise ValueError("禁止克隆受保护的表头行")
    if not can_clone_row(src_row):
        raise ValueError("含嵌套表格或文档对象的行不能克隆")
    anchor_idx = template_row if insert_after_row is None else insert_after_row
    if not 0 <= anchor_idx < len(table.rows):
        raise ValueError(f"插入锚点行索引超出范围：{anchor_idx}")

    anchor_tr = table.rows[anchor_idx]._tr
    prototype = deepcopy(src_row._tr)
    _clear_cloned_row(prototype)
    cursor = anchor_tr
    for _ in range(count):
        new_tr = deepcopy(prototype)
        cursor.addnext(new_tr)
        cursor = new_tr
    return f"在 table:{table_index} 第 {anchor_idx + 1} 行后克隆插入 {count} 行"


def delete_table_rows(doc: Document, table_index: int, row_indices: list[int]) -> str:
    """Delete non-header data rows from a Word table by 0-based row indices."""
    if not 0 <= table_index < len(doc.tables):
        raise ValueError(f"Word 表格索引超出范围：{table_index}")
    table = doc.tables[table_index]
    drop = sorted(set(row_indices))
    if not drop:
        raise ValueError("请指定至少一行待删除索引")
    if any(not isinstance(i, int) or i < 0 or i >= len(table.rows) for i in drop):
        raise ValueError(f"table:{table_index} 删除行索引超出范围")
    if len(drop) >= len(table.rows):
        raise ValueError(f"不能删除 table:{table_index} 的全部行")
    for idx in drop:
        row = table.rows[idx]
        if is_table_header(row._tr):
            raise ValueError(f"table:{table_index} 第 {idx + 1} 行属于受保护的表头，禁止删除")
        if any(node.tag in {qn("w:fldSimple"), qn("w:fldChar")} for node in row._tr.iter()):
            raise ValueError(f"table:{table_index} 第 {idx + 1} 行包含 Word 公式或域，禁止删除")
    for idx in reversed(drop):
        tr = table.rows[idx]._tr
        tr.getparent().remove(tr)
    return f"删除 table:{table_index} 第 {', '.join(str(i + 1) for i in drop)} 行"


def toggle_checkboxes(doc: Document, toggles: list[dict]) -> list[str]:
    """Toggle Unicode checkbox characters (☐/□ <-> ☑/■) cleanly in paragraphs or table cells."""
    targets = dict(word_targets(doc))
    operations: list[str] = []
    for item in toggles:
        address = str(item.get("address") or "").strip()
        if address not in targets:
            raise ValueError(f"不存在的复选框位置：{address}")
        target = targets[address]
        _assert_writable(target, address)
        checked = bool(item.get("checked", True))
        option_text = str(item.get("option_text") or "").strip()
        index = item.get("index")
        paragraphs = [target] if isinstance(target, Paragraph) else list(target.paragraphs)

        matches: list[tuple[Paragraph, int, str]] = []
        for p in paragraphs:
            text = p.text
            if option_text:
                opt_pos = text.find(option_text)
                if opt_pos != -1:
                    search_start = max(0, opt_pos - 6)
                    for pos in range(opt_pos - 1, search_start - 1, -1):
                        if text[pos] in _ALL_BOXES:
                            matches.append((p, pos, text[pos]))
                            break
            else:
                for pos, ch in enumerate(text):
                    if ch in _ALL_BOXES:
                        matches.append((p, pos, ch))

        if not matches:
            raise ValueError(f"未在 {address} 找到可切换的复选框符号")
        if index is not None:
            if not isinstance(index, int) or not 0 <= index < len(matches):
                raise ValueError(f"{address} 的复选框索引超出范围：{index}")
            p, pos, current = matches[index]
        elif len(matches) != 1:
            raise ValueError(f"{address} 存在多个复选框，请指定 option_text 或 index")
        else:
            p, pos, current = matches[0]

        if checked:
            replacement = "☑" if current in {"☐", "☑"} else "■"
        else:
            replacement = "☐" if current in {"☐", "☑"} else "□"
        replace_span(p, pos, pos + 1, replacement)
        label = option_text or f"第 {(index or 0) + 1} 个选项"
        action = "勾选" if checked else "取消勾选"
        operations.append(f"{address} {action}「{label}」")
    return operations


def _next_revision_id(doc: Document) -> int:
    existing = [
        int(val)
        for node in doc.element.xpath(".//w:ins | .//w:del")
        if (val := node.get(qn("w:id"))) and val.isdigit()
    ]
    return max(existing, default=0) + 1


def apply_track_changes(
    doc: Document, changes: list[dict], *, author: str = "Folio"
) -> list[str]:
    """Apply OOXML Track Changes (<w:del> + <w:ins>) to exact text occurrences."""
    targets = dict(word_targets(doc))
    rev_id = _next_revision_id(doc)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    operations: list[str] = []

    for item in changes:
        address = str(item.get("address") or "").strip()
        old = str(item.get("old") or "")
        new = str(item.get("new") or "")
        if not old and not new:
            raise ValueError("修订项须至少提供 old 或 new")
        if address not in targets:
            raise ValueError(f"不存在的修订位置：{address}")
        target = targets[address]
        _assert_writable(target, address)
        paragraphs = [target] if isinstance(target, Paragraph) else list(target.paragraphs)

        hits = [(p, p.text.find(old)) for p in paragraphs if old and old in p.text]
        if not old:
            p = next((cand for cand in paragraphs if cand.text.strip()), paragraphs[0])
            start = len(p.text)
            hits = [(p, start)]
        if len(hits) != 1:
            raise ValueError(f"修订原文在 {address} 未找到或不唯一，无法生成修订痕迹")
        p, start = hits[0]
        end = start + len(old)
        matched = span_runs(p, start, end) if old else []

        rpr = None
        if matched:
            first_run, left, _ = matched[0]
            last_run, _, right = matched[-1]
            rpr = first_run._element.find(qn("w:rPr"))
            prefix_text = first_run.text[:left]
            suffix_text = last_run.text[right:]
            first_run.text = prefix_text
            for mid_run, _, _ in matched[1:-1]:
                mid_run.text = ""
            if len(matched) > 1:
                last_run.text = ""
            anchor_el = first_run._element
        else:
            anchor_run = p.add_run("")
            anchor_el = anchor_run._element
            suffix_text = ""

        inserted_nodes = []
        if old:
            del_el = OxmlElement("w:del")
            del_el.set(qn("w:id"), str(rev_id))
            del_el.set(qn("w:author"), author)
            del_el.set(qn("w:date"), stamp)
            rev_id += 1
            del_run = OxmlElement("w:r")
            if rpr is not None:
                del_run.append(deepcopy(rpr))
            del_text = OxmlElement("w:delText")
            del_text.set(qn("xml:space"), "preserve")
            del_text.text = old
            del_run.append(del_text)
            del_el.append(del_run)
            inserted_nodes.append(del_el)

        if new:
            ins_el = OxmlElement("w:ins")
            ins_el.set(qn("w:id"), str(rev_id))
            ins_el.set(qn("w:author"), author)
            ins_el.set(qn("w:date"), stamp)
            rev_id += 1
            ins_run = OxmlElement("w:r")
            if rpr is not None:
                ins_run.append(deepcopy(rpr))
            ins_text = OxmlElement("w:t")
            ins_text.set(qn("xml:space"), "preserve")
            ins_text.text = new
            ins_run.append(ins_text)
            ins_el.append(ins_run)
            inserted_nodes.append(ins_el)

        if suffix_text:
            tail_run = OxmlElement("w:r")
            if rpr is not None:
                tail_run.append(deepcopy(rpr))
            tail_t = OxmlElement("w:t")
            tail_t.set(qn("xml:space"), "preserve")
            tail_t.text = suffix_text
            tail_run.append(tail_t)
            inserted_nodes.append(tail_run)

        cursor = anchor_el
        for node in inserted_nodes:
            cursor.addnext(node)
            cursor = node
        operations.append(f"{address} 修订「{old[:16]}」→「{new[:16]}」")
    return operations


def verify_track_changes(output_path: Path) -> None:
    """Verify saved DOCX contains native Track Changes revision elements."""
    verified = Document(output_path)
    if not verified.element.xpath(".//w:ins | .//w:del"):
        raise ValueError("Word 修订痕迹回读校验失败")


def apply_table_layout(doc: Document, rules: list[dict]) -> list[str]:
    """Adjust Word table column widths and/or prevent table rows from splitting across pages."""
    operations: list[str] = []
    for rule in rules:
        table_idx = int(rule["table"])
        if not 0 <= table_idx < len(doc.tables):
            raise ValueError(f"Word 表格索引超出范围：{table_idx}")
        table = doc.tables[table_idx]
        col_widths = rule.get("column_widths_cm")
        prevent_split = bool(rule.get("prevent_row_split"))
        row_indices = rule.get("row_indices")
        if not col_widths and not prevent_split:
            raise ValueError("table_layouts 须指定 column_widths_cm 或 prevent_row_split")

        parts = []
        if col_widths is not None:
            widths = [float(w) for w in col_widths]
            col_count = len(table.columns)
            if len(widths) != col_count or any(not 0.5 <= w <= 25.0 for w in widths):
                raise ValueError(
                    f"table:{table_idx} 列宽须为 {col_count} 个 0.5–25.0 cm 数值"
                )
            table.autofit = False
            grid_cols = table._tbl.xpath("./w:tblGrid/w:gridCol")
            for idx, w in enumerate(widths):
                twips = int(round(w * 567))
                if idx < len(grid_cols):
                    grid_cols[idx].set(qn("w:w"), str(twips))
                table.columns[idx].width = Cm(w)
            for row in table.rows:
                seen_tcs: set[int] = set()
                for c_idx, cell in enumerate(row.cells):
                    if id(cell._tc) in seen_tcs:
                        continue
                    seen_tcs.add(id(cell._tc))
                    tc_pr = cell._tc.tcPr
                    span = 1
                    if tc_pr is not None:
                        gs = tc_pr.find(qn("w:gridSpan"))
                        if gs is not None and gs.get(qn("w:val")):
                            span = int(gs.get(qn("w:val")))
                    cell.width = Cm(sum(widths[c_idx : c_idx + span]))
            parts.append("列宽 " + "/".join(f"{w:.1f}cm" for w in widths))

        if prevent_split:
            if row_indices is not None:
                targets = sorted({int(r) for r in row_indices})
                if any(r < 0 or r >= len(table.rows) for r in targets):
                    raise ValueError(f"table:{table_idx} 行索引超出范围")
            else:
                targets = list(range(len(table.rows)))
            for r_idx in targets:
                tr_pr = table.rows[r_idx]._tr.get_or_add_trPr()
                if tr_pr.find(qn("w:cantSplit")) is None:
                    tr_pr.append(OxmlElement("w:cantSplit"))
            parts.append(f"禁止跨页断行（{len(targets)} 行）")

        operations.append(f"调整 table:{table_idx} 布局（{', '.join(parts)}）")
    return operations


def _shade_cell(cell, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)
    tc_pr.append(shd)


def _add_page_number_field(paragraph: Paragraph) -> None:
    run = paragraph.add_run("第 ")
    run.font.size = Pt(9)
    set_east_asia_font(run, "宋体")
    fld = parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="PAGE"/>')
    paragraph._p.append(fld)
    tail = paragraph.add_run(" 页")
    tail.font.size = Pt(9)
    set_east_asia_font(tail, "宋体")


def generate_rich_docx(
    output: Path,
    *,
    title: str,
    sections: list[dict],
    header_text: str = "",
    footer_text: str = "",
    page_numbers: bool = False,
    image_specs: list[dict] | None = None,
) -> None:
    """Create a structured multi-section Word document with headings, tables, and media."""
    doc = Document()
    section = doc.sections[0]
    if header_text.strip():
        hp = section.header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hr = hp.add_run(header_text.strip())
        hr.font.size = Pt(9)
        set_east_asia_font(hr, "宋体")
    if footer_text.strip() or page_numbers:
        fp = section.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if footer_text.strip():
            fr = fp.add_run(footer_text.strip() + ("  " if page_numbers else ""))
            fr.font.size = Pt(9)
            set_east_asia_font(fr, "宋体")
        if page_numbers:
            _add_page_number_field(fp)

    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_run = title_p.add_run(title.strip())
    title_run.bold = True
    title_run.font.size = Pt(16)
    set_east_asia_font(title_run, "黑体")

    for block in sections:
        if not isinstance(block, dict):
            raise ValueError("Word 章节块须为对象")
        if heading := str(block.get("heading") or "").strip():
            level = max(1, min(3, int(block.get("level") or 1)))
            hp = doc.add_heading(level=level)
            hr = hp.add_run(heading)
            hr.bold = True
            hr.font.size = Pt({1: 14, 2: 13, 3: 12}[level])
            set_east_asia_font(hr, "黑体")
        for text in block.get("paragraphs") or ():
            clean = str(text).strip()
            if not clean:
                continue
            bp = doc.add_paragraph()
            bp.paragraph_format.line_spacing = 1.5
            br = bp.add_run(clean)
            br.font.size = Pt(12)
            set_east_asia_font(br, "宋体")
        if tbl_spec := block.get("table"):
            if not isinstance(tbl_spec, dict):
                raise ValueError("Word 表格块须为对象")
            cols = [str(c) for c in tbl_spec.get("columns") or []]
            rows = list(tbl_spec.get("rows") or [])
            if not cols:
                raise ValueError("Word 表格块缺少 columns")
            table = doc.add_table(rows=len(rows) + 1, cols=len(cols))
            table.style = "Table Grid"
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            tbl_pr = table.rows[0]._tr.get_or_add_trPr()
            tbl_pr.append(OxmlElement("w:tblHeader"))
            for c_idx, col_name in enumerate(cols):
                cell = table.rows[0].cells[c_idx]
                _shade_cell(cell, "EDF2F8")
                run = cell.paragraphs[0].add_run(col_name)
                run.bold = True
                run.font.size = Pt(10.5)
                set_east_asia_font(run, "黑体")
            for r_idx, row_vals in enumerate(rows, start=1):
                if not isinstance(row_vals, (list, tuple, dict)):
                    raise ValueError("Word 表格行须为列表或对象")
                for c_idx in range(len(cols)):
                    if isinstance(row_vals, dict):
                        val = row_vals.get(cols[c_idx], "")
                    else:
                        val = row_vals[c_idx] if c_idx < len(row_vals) else ""
                    cell = table.rows[r_idx].cells[c_idx]
                    run = cell.paragraphs[0].add_run("" if val is None else str(val))
                    run.font.size = Pt(10.5)
                    set_east_asia_font(run, "宋体")
        if block.get("page_break"):
            doc.add_page_break()

    initial_shapes = len(doc.inline_shapes)
    if image_specs:
        embed_images_in_docx(doc, list(image_specs))
    doc.save(output)
    if image_specs:
        verify_embedded_images(output, initial_shapes + len(image_specs))
