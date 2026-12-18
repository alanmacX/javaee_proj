"""Pure DOCX image/screenshot embedding with header/field hard protections and verification."""

from pathlib import Path

from docx import Document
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
