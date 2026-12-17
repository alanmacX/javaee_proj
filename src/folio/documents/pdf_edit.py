"""Native PDF page editing and annotation writer built on pypdf."""

import re
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.annotations import FreeText, Text

from folio.documents.convert import assemble_pdf
from folio.documents.pdf_forms import fill_pdf_form

_PAGE_ADDRESS_RE = re.compile(r"^(?:page:)?(\d+)(?:/.*)?$")
_COLOR_HEX = {
    "amber": "fff3c4",
    "blue": "dbeafe",
    "green": "dcfce7",
    "rose": "ffe4e6",
}


def parse_pdf_page(address: str, total_pages: int) -> int:
    """Resolve 1-based page number from address (e.g. 'page:2' or '2'); default to page 1."""
    clean = (address or "").strip()
    if not clean or clean in {"document", "all"}:
        return 1
    match = _PAGE_ADDRESS_RE.fullmatch(clean)
    if match:
        page = int(match.group(1))
        if 1 <= page <= total_pages:
            return page
        raise ValueError(f"PDF 页码超出范围：{page}（共 {total_pages} 页）")
    return 1


def annotate_pdf(source: Path, output: Path, annotations: list[dict]) -> list[str]:
    """Write native PDF Text (sticky note) annotations onto a copy of source and verify."""
    if not annotations:
        raise ValueError("请提供至少一条批注")
    reader = PdfReader(source)
    if not reader.pages:
        raise ValueError("PDF 文件不包含有效页面")
    writer = PdfWriter()
    writer.append(reader)

    per_page_index: dict[int, int] = {}
    operations: list[str] = []
    total_pages = len(writer.pages)
    for item in annotations:
        page_num = item.get("page")
        if not isinstance(page_num, int) or not (1 <= page_num <= total_pages):
            address = str(item.get("address") or "page:1")
            page_num = parse_pdf_page(address, total_pages)
        page = writer.pages[page_num - 1]
        box = page.mediabox
        width = float(box.width) or 595.0
        height = float(box.height) or 842.0
        slot = per_page_index.get(page_num, 0)
        per_page_index[page_num] = slot + 1

        author = str(item.get("author") or "Folio")
        content = str(item.get("content") or "").strip()
        quote = str(item.get("quote") or "").strip()
        color = _COLOR_HEX.get(str(item.get("color") or "amber"), "fff3c4")
        body = f"[{author}] {content}" if not quote else f"[{author}] ({quote[:40]}) {content}"

        bbox = item.get("bbox")
        if isinstance(bbox, dict) and all(k in bbox for k in ("x", "y", "w", "h")):
            x1 = max(0.0, min(width, float(bbox["x"]) * width))
            x2 = max(x1 + 16.0, min(width, (float(bbox["x"]) + float(bbox["w"])) * width))
            y2 = max(16.0, min(height, height - float(bbox["y"]) * height))
            y1 = max(0.0, min(y2 - 16.0, height - (float(bbox["y"]) + float(bbox["h"])) * height))
            note_rect = (max(0.0, x2 - 20.0), max(0.0, y2 - 20.0), x2, y2)
            free_rect = (x1, y1, x2, y2)
        else:
            y_top = max(60.0, height - 48.0 - slot * 64.0)
            note_rect = (max(20.0, width - 36.0), y_top - 20.0, max(36.0, width - 16.0), y_top)
            free_rect = (max(20.0, width - 210.0), y_top - 48.0, max(40.0, width - 42.0), y_top)
        writer.add_annotation(page_number=page_num - 1, annotation=Text(rect=note_rect, text=body))
        if item.get("free_text") or isinstance(bbox, dict):
            writer.add_annotation(
                page_number=page_num - 1,
                annotation=FreeText(
                    text=body[:240],
                    rect=free_rect,
                    font_size="10pt",
                    font_color="1e293b",
                    border_color="d97706",
                    background_color=color,
                ),
            )
        operations.append(f"PDF 第 {page_num} 页添加批注：{content[:28]}")

    with output.open("wb") as handle:
        writer.write(handle)

    verified = PdfReader(output)
    for page_num in per_page_index:
        annots = verified.pages[page_num - 1].get("/Annots")
        if not annots:
            raise ValueError(f"PDF 批注回读校验失败：page:{page_num}")
    return operations


def edit_pdf(
    source: Path,
    output: Path,
    *,
    delete_pages: list[int] | None = None,
    keep_pages: list[int] | None = None,
    rotate_pages: dict[int, int] | None = None,
    form_values: dict[str, str] | None = None,
    merge_paths: list[tuple[Path, str]] | None = None,
    annotations: list[dict] | None = None,
) -> tuple[list[str], int]:
    """Edit a PDF copy: delete/extract/reorder/rotate pages, fill AcroForm, merge, or annotate."""
    if delete_pages and keep_pages is not None:
        raise ValueError("delete_pages 与 keep_pages 不能同时指定")
    if form_values and (delete_pages or keep_pages is not None or rotate_pages or merge_paths):
        raise ValueError("填写 PDF 表单域请单独调用，不要与删页/旋转/合并混用")
    reader = PdfReader(source)
    if reader.is_encrypted:
        raise ValueError("请先移除 PDF 密码保护再编辑")
    total = len(reader.pages)
    if total == 0:
        raise ValueError("PDF 文件不包含有效页面")

    if form_values:
        ops = fill_pdf_form(source, output, form_values)
        if annotations:
            tmp = output.with_suffix(".form.tmp.pdf")
            output.replace(tmp)
            try:
                ops.extend(annotate_pdf(tmp, output, annotations))
            finally:
                tmp.unlink(missing_ok=True)
        return ops, len(ops)

    operations: list[str] = []
    if keep_pages is not None:
        if not keep_pages:
            raise ValueError("keep_pages 至少须指定一个页码")
        if any(p < 1 or p > total for p in keep_pages):
            raise ValueError(f"提取页码超出范围（1–{total}）")
        kept = list(keep_pages)
        operations.append(f"提取/重排页码：{', '.join(map(str, keep_pages))}")
    elif delete_pages:
        drop = set(delete_pages)
        if any(p < 1 or p > total for p in drop):
            raise ValueError(f"删除页码超出范围（1–{total}）")
        kept = [i for i in range(1, total + 1) if i not in drop]
        if not kept:
            raise ValueError("不能删除 PDF 的全部页面")
        operations.append(f"删除第 {', '.join(map(str, sorted(drop)))} 页")
    else:
        kept = list(range(1, total + 1))

    rotations: dict[int, int] = {}
    for raw_page, raw_deg in (rotate_pages or {}).items():
        page_num = int(raw_page)
        deg = int(raw_deg)
        if not 1 <= page_num <= total:
            raise ValueError(f"旋转页码超出范围（1–{total}）：{page_num}")
        if deg % 90 != 0 or deg % 360 not in {90, 180, 270}:
            raise ValueError(f"旋转角度须为 90、180 或 270：{deg}")
        rotations[page_num] = deg % 360

    writer = PdfWriter()
    for page_num in kept:
        page = writer.add_page(reader.pages[page_num - 1])
        if page_num in rotations:
            page.rotate(rotations[page_num])
    if rotations:
        desc = "、".join(f"第 {p} 页 {d}°" for p, d in sorted(rotations.items()))
        operations.append(f"旋转页面：{desc}")
    expected_total_pages = len(kept)

    if merge_paths:
        # Support merging PDFs, Office docs (.docx/.xlsx), and images via assemble_pdf.
        has_non_pdf = any(Path(mp).suffix.lower() != ".pdf" for mp, _ in merge_paths)
        if has_non_pdf:
            base_tmp = output.with_suffix(".base.tmp.pdf")
            with base_tmp.open("wb") as handle:
                writer.write(handle)
            try:
                sources = [(base_tmp, source.name, None)] + [
                    (Path(mp), mn, None) for mp, mn in merge_paths
                ]
                merge_ops, expected_total_pages = assemble_pdf(sources, output)
                operations.extend(merge_ops[1:])
            finally:
                base_tmp.unlink(missing_ok=True)
            if annotations:
                ann_tmp = output.with_suffix(".ann.tmp.pdf")
                output.replace(ann_tmp)
                try:
                    operations.extend(annotate_pdf(ann_tmp, output, annotations))
                finally:
                    ann_tmp.unlink(missing_ok=True)
            return operations, len(operations)

        for merge_path, merge_name in merge_paths:
            if not Path(merge_path).is_file():
                raise ValueError(f"待合并文件不存在：「{merge_name}」")
            m_reader = PdfReader(merge_path)
            if m_reader.is_encrypted:
                raise ValueError(f"无法合并已加密的 PDF：「{merge_name}」")
            m_total = len(m_reader.pages)
            if m_total == 0:
                raise ValueError(f"PDF 文件不包含有效页面：「{merge_name}」")
            expected_total_pages += m_total
            if expected_total_pages > 500:
                raise ValueError("合并后 PDF 总页数超过 500 页上限")
            for m_page in m_reader.pages:
                writer.add_page(m_page)
            operations.append(f"合并「{merge_name}」（{m_total} 页）")

    if annotations:
        temp_path = output.with_suffix(".tmp.pdf")
        with temp_path.open("wb") as handle:
            writer.write(handle)
        try:
            annot_ops = annotate_pdf(temp_path, output, annotations)
            operations.extend(annot_ops)
        finally:
            temp_path.unlink(missing_ok=True)
        verified = PdfReader(output)
        if len(verified.pages) != expected_total_pages:
            raise ValueError("PDF 编辑回读校验失败")
    else:
        if not operations:
            raise ValueError("未指定任何有效的 PDF 修改操作")
        with output.open("wb") as handle:
            writer.write(handle)
        verified = PdfReader(output)
        if len(verified.pages) != expected_total_pages:
            raise ValueError("PDF 编辑回读校验失败")
    return operations, len(operations)
