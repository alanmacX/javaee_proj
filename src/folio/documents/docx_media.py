"""Pure DOCX image/screenshot embedding with header/field hard protections and verification."""

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm
from docx.text.paragraph import Paragraph

from folio.documents.docx_read import is_table_header, word_targets
from folio.documents.word_text import replace_text


def _assert_writable_image_target(item, address: str, *, generated: bool = False) -> None:
    if not isinstance(item, Paragraph):
        if is_table_header(item._tc.getparent()) or (
            generated and address.startswith("table:0/row:0/")
        ):
            raise ValueError(f"位置属于受保护的表头，禁止覆盖：{address}")
    if item._element.xpath(".//w:fldSimple | .//w:fldChar | .//w:instrText"):
        raise ValueError(f"位置包含 Word 公式或域，禁止覆盖：{address}")


def embed_images_in_docx(
    doc: Document, specs: list[dict], *, generated: bool = False
) -> list[str]:
    """Embed PNG/JPEG screenshots into a Word document and return operation descriptions."""
    if not specs:
        return []
    targets = dict(word_targets(doc))
    operations: list[str] = []
    cleared_placeholders: set[tuple[str, str]] = set()
    for spec in specs:
        image_path = Path(spec["image_path"])
        if not image_path.is_file():
            raise ValueError(f"待插入图片文件不存在：{image_path.name}")
        address = spec.get("address")
        is_append = address is None or str(address).strip() in {"", "append"}
        caption = str(spec.get("caption") or "").strip()
        replace_placeholder = str(spec.get("replace_placeholder") or "")
        page_break_before = bool(spec.get("page_break_before"))
        source_label = str(spec.get("source_label") or image_path.name)

        if is_append:
            if replace_placeholder:
                raise ValueError("文末追加插图不能同时指定 replace_placeholder")
            width_cm = float(spec.get("width_cm") or 12.0)
            if not 0.5 <= width_cm <= 18.0:
                raise ValueError("图片宽度须在 0.5–18.0 cm 之间")
            target_p = doc.add_paragraph()
            if page_break_before:
                target_p.paragraph_format.page_break_before = True
            target_p.add_run().add_picture(str(image_path), width=Cm(width_cm))
            if caption:
                doc.add_paragraph(caption)
            operations.append(f"文末插入截图「{source_label}」")
            continue

        addr = str(address).strip()
        if addr not in targets:
            raise ValueError(f"不存在或不可写的位置：{addr}")
        item = targets[addr]
        _assert_writable_image_target(item, addr, generated=generated)

        default_width = 12.0 if isinstance(item, Paragraph) else 6.5
        width_cm = float(spec.get("width_cm") or default_width)
        if not 0.5 <= width_cm <= 18.0:
            raise ValueError("图片宽度须在 0.5–18.0 cm 之间")

        if isinstance(item, Paragraph):
            if replace_placeholder:
                replaced = replace_text(item, replace_placeholder, "")
                if replaced > 0:
                    cleared_placeholders.add((addr, replace_placeholder))
                elif (addr, replace_placeholder) not in cleared_placeholders:
                    raise ValueError(f"未在目标段落找到占位标记「{replace_placeholder}」：{addr}")
            if page_break_before:
                item.paragraph_format.page_break_before = True
            item.add_run().add_picture(str(image_path), width=Cm(width_cm))
            if caption:
                cap_run = item.add_run()
                cap_run.add_break()
                cap_run.add_text(caption)
        else:
            cell_width = getattr(item, "width", None)
            if cell_width:
                max_cell_cm = float(cell_width) / 360_000.0 - 0.4
                if max_cell_cm >= 2.0:
                    width_cm = min(width_cm, max_cell_cm)
            if replace_placeholder:
                replaced = sum(
                    replace_text(p, replace_placeholder, "")
                    for p in item.paragraphs
                    if replace_placeholder in p.text
                )
                if replaced > 0:
                    cleared_placeholders.add((addr, replace_placeholder))
                elif (addr, replace_placeholder) not in cleared_placeholders:
                    raise ValueError(f"未在目标单元格找到占位标记「{replace_placeholder}」：{addr}")
            empty_p = next(
                (
                    p
                    for p in item.paragraphs
                    if not p.text.strip() and not p._element.xpath(".//w:drawing")
                ),
                None,
            )
            target_p = empty_p if empty_p is not None else item.add_paragraph()
            if page_break_before:
                target_p.paragraph_format.page_break_before = True
            target_p.add_run().add_picture(str(image_path), width=Cm(width_cm))
            if caption:
                item.add_paragraph(caption)

        operations.append(f"在 {addr} 插入截图「{source_label}」")
    return operations


def verify_embedded_images(output_path: Path, expected_min_shapes: int) -> None:
    """Re-read the saved DOCX and verify that at least expected_min_shapes inline shapes exist."""
    verified = Document(output_path)
    if len(verified.inline_shapes) < expected_min_shapes:
        raise ValueError("Word 图片嵌入回读校验失败")


_ALIGNMENTS = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
}


def _collect_drawings(doc: Document, address: str | None):
    if address is not None and address.strip():
        addr = address.strip()
        targets = dict(word_targets(doc))
        if addr not in targets:
            raise ValueError(f"不存在的图片调整位置：{addr}")
        item = targets[addr]
        if isinstance(item, Paragraph):
            paragraphs = [(item, None)]
        else:
            cell_width = getattr(item, "width", None)
            paragraphs = [(p, cell_width) for p in item.paragraphs]
        label = addr
    else:
        paragraphs = [(p, None) for p in doc.paragraphs]
        for table in doc.tables:
            seen_tcs: set[int] = set()
            for row in table.rows:
                for cell in row.cells:
                    if id(cell._tc) in seen_tcs:
                        continue
                    seen_tcs.add(id(cell._tc))
                    cell_width = getattr(cell, "width", None)
                    for p in cell.paragraphs:
                        paragraphs.append((p, cell_width))
        label = "全部嵌入图片"

    drawings = []
    for p, cell_width in paragraphs:
        for drawing in p._element.xpath(".//*[local-name()='drawing']"):
            drawings.append((p, drawing, cell_width))
    return label, drawings


def adjust_images_in_docx(doc: Document, rules: list[dict]) -> list[str]:
    """Resize, fit-to-cell, and align existing embedded images in a Word document."""
    operations: list[str] = []
    for rule in rules:
        width_cm = rule.get("width_cm")
        fit_cell = bool(rule.get("fit_cell"))
        alignment = rule.get("alignment")
        image_index = rule.get("image_index")
        if width_cm is None and not fit_cell and not alignment:
            raise ValueError("adjust_images 须至少指定 width_cm、fit_cell 或 alignment")

        label, drawings = _collect_drawings(doc, rule.get("address"))
        if not drawings:
            raise ValueError(f"未在指定位置找到可调整的嵌入图片：{label}")
        if image_index is not None:
            idx = int(image_index)
            if not 0 <= idx < len(drawings):
                raise ValueError(f"图片索引超出范围：{idx}（共 {len(drawings)} 张）")
            drawings = [drawings[idx]]

        for paragraph, drawing, cell_width in drawings:
            extents = drawing.xpath(".//*[local-name()='extent']") + drawing.xpath(
                ".//*[local-name()='ext']"
            )
            if extents and (width_cm is not None or fit_cell):
                primary = extents[0]
                old_cx = int(primary.get("cx") or 0)
                old_cy = int(primary.get("cy") or 0)
                new_cx = int(round(float(width_cm) * 360_000)) if width_cm is not None else old_cx
                if cell_width and (fit_cell or width_cm is not None):
                    max_cx = int(cell_width) - int(0.4 * 360_000)
                    if max_cx >= int(2.0 * 360_000):
                        new_cx = min(new_cx, max_cx) if new_cx > 0 else max_cx
                if new_cx > 0:
                    new_cy = (
                        max(1, round(old_cy * (new_cx / old_cx)))
                        if old_cx > 0 and old_cy > 0
                        else old_cy
                    )
                    for ext in extents:
                        ext.set("cx", str(new_cx))
                        if new_cy > 0:
                            ext.set("cy", str(new_cy))
            if alignment in _ALIGNMENTS:
                paragraph.alignment = _ALIGNMENTS[alignment]

        parts = []
        if width_cm is not None:
            parts.append(f"宽 {float(width_cm):.1f}cm")
        if fit_cell:
            parts.append("适配单元格")
        if alignment:
            parts.append(f"对齐={alignment}")
        operations.append(f"调整 {label}（{len(drawings)} 张，{', '.join(parts)}）")
    return operations
