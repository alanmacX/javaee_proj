"""Native multi-format annotation export (.pdf, .docx, .xlsx, .md, .txt)."""

from contextlib import closing
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from openpyxl.comments import Comment

from folio.documents.docx_read import word_targets
from folio.documents.pdf_edit import annotate_pdf
from folio.documents.xlsx_read import EXCEL_ADDR_RE


def _export_docx_annotations(source: Path, output: Path, annotations: list[dict]) -> list[str]:
    doc = Document(source)
    targets = dict(word_targets(doc))
    operations: list[str] = []
    for item in annotations:
        address = str(item.get("address") or "").strip()
        content = str(item.get("content") or "").strip()
        author = str(item.get("author") or "Folio")
        if not content:
            continue
        target = targets.get(address)
        if target is None:
            if doc.paragraphs:
                target = doc.paragraphs[0]
                address = "paragraph:0"
            elif targets:
                address, target = next(iter(targets.items()))
            else:
                raise ValueError("Word 文档中没有可锚定批注的段落或单元格")
        paragraphs = [target] if isinstance(target, Paragraph) else target.paragraphs
        anchor_p = next((p for p in paragraphs if p.text.strip()), paragraphs[0])
        runs = list(anchor_p.runs)
        if not runs:
            runs = [anchor_p.add_run("")]
        doc.add_comment(runs, text=content, author=author, initials=author[:1] or "F")
        operations.append(f"Word {address} 添加批注：{content[:28]}")
    if not operations:
        raise ValueError("请提供至少一条有效批注")
    doc.save(output)
    verified = Document(output)
    if len(verified.comments) < len(operations):
        raise ValueError("Word 批注回读校验失败")
    return operations


def _export_xlsx_annotations(source: Path, output: Path, annotations: list[dict]) -> list[str]:
    operations: list[str] = []
    with closing(load_workbook(source)) as book:
        for item in annotations:
            address = str(item.get("address") or "").strip()
            content = str(item.get("content") or "").strip()
            author = str(item.get("author") or "Folio")
            if not content:
                continue
            match = EXCEL_ADDR_RE.fullmatch(address)
            if match and match["sheet"] in book.sheetnames:
                sheet = book[match["sheet"]]
                coord = f"{match['col'].upper()}{match['row']}"
            else:
                sheet = book.active
                coord = "A1"
                address = f"{sheet.title}!A1"
            cell = sheet[coord]
            entry = f"[{author}] {content}"
            if cell.comment is not None and cell.comment.text:
                cell.comment = Comment(f"{cell.comment.text}\n{entry}", author)
            else:
                cell.comment = Comment(entry, author)
            operations.append(f"Excel {address} 添加批注：{content[:28]}")
        if not operations:
            raise ValueError("请提供至少一条有效批注")
        book.save(output)
    with closing(load_workbook(output)) as verified:
        if not any(
            cell.comment is not None
            for sheet in verified.worksheets
            for cell in sheet._cells.values()
        ):
            raise ValueError("Excel 批注回读校验失败")
    return operations


def _export_text_annotations(source: Path, output: Path, annotations: list[dict]) -> list[str]:
    body = source.read_text(encoding="utf-8")
    lines = [
        f"- [{item.get('address') or '全文'}]（{item.get('author') or 'Folio'}）：{item['content']}"
        for item in annotations
        if str(item.get("content") or "").strip()
    ]
    if not lines:
        raise ValueError("请提供至少一条有效批注")
    section = "\n\n---\n### 批注记录\n" + "\n".join(lines) + "\n"
    output.write_text(body.rstrip() + section, encoding="utf-8")
    return [f"文本追加 {len(lines)} 条批注"]


def export_annotated_copy(source: Path, output: Path, annotations: list[dict]) -> list[str]:
    """Export annotations into a native copy (.pdf, .docx, .xlsx, .md, .txt) and verify."""
    suffix = source.suffix.lower()
    if suffix == ".pdf":
        return annotate_pdf(source, output, annotations)
    if suffix == ".docx":
        return _export_docx_annotations(source, output, annotations)
    if suffix == ".xlsx":
        return _export_xlsx_annotations(source, output, annotations)
    if suffix in {".md", ".txt"}:
        return _export_text_annotations(source, output, annotations)
    raise ValueError(f"暂不支持为 {suffix} 导出批注副本")
