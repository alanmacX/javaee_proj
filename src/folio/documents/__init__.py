from pathlib import Path
from zipfile import ZipFile

from folio.documents.docx_read import docx_slots, docx_structure, read_docx
from folio.documents.image_read import IMAGE_FORMATS, image_structure, read_image
from folio.documents.markdown_read import markdown_structure, read_markdown
from folio.documents.pdf_read import pdf_structure, read_pdf
from folio.documents.tables import generate_summary_table as generate_summary_table
from folio.documents.text import read_text
from folio.documents.word_text import set_east_asia_font as set_east_asia_font
from folio.documents.xlsx_read import xlsx_structure

TEMPLATE_FORMATS = {".docx", ".xlsx"}
SUPPORTED = TEMPLATE_FORMATS | {".txt", ".md", ".pdf"} | IMAGE_FORMATS
MAX_TEXT = 5_000_000


def parse(path: Path) -> list[dict]:
    """Produce stable block addresses for source citations and template patching."""
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError("仅支持 .txt、.md、.docx、.xlsx、.pdf、.png、.jpg、.jpeg 格式")
    if suffix in TEMPLATE_FORMATS:
        with ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError("文档解压后体积超过 100MB 上限")
    blocks: list[dict] = []

    def add(address: str, text, **metadata):
        blocks.append({
            "address": address, "text": str(text) if text is not None else "", **metadata
        })
        if len(blocks) > (200000 if suffix == ".xlsx" else 30000):
            raise ValueError("文档内容过长，超出解析上限")

    if suffix == ".md":
        read_markdown(path, add)
    elif suffix == ".txt":
        text, _ = read_text(path)
        for index, line in enumerate(text.splitlines()):
            for start in range(0, max(1, len(line)), 2000):
                add(f"line:{index}/offset:{start}", line[start : start + 2000])
    elif suffix == ".docx":
        read_docx(path, add)
    elif suffix == ".pdf":
        read_pdf(path, add, MAX_TEXT)
    elif suffix in IMAGE_FORMATS:
        read_image(path, add)
    else:
        from folio.documents.xlsx_read import read_xlsx

        read_xlsx(path, add)
    if sum(len(b["text"]) for b in blocks) > (4 * MAX_TEXT if suffix == ".xlsx" else MAX_TEXT):
        raise ValueError("文档字数超出解析上限")
    return blocks


def form_structure(
    path: Path,
    *,
    append_starts=None,
    original=None,
    written_addresses=frozenset(),
    allow_append=True,
    slot_patches=(),
):
    if path.suffix == ".xlsx":
        return {"sheets": xlsx_structure(path, append_starts, written_addresses)}
    if path.suffix == ".docx":
        return {
            "tables": docx_structure(path, original, written_addresses, allow_append=allow_append),
            "word_slots": docx_slots(path, original, slot_patches),
        }
    if path.suffix == ".md":
        return markdown_structure(path)
    if path.suffix.lower() == ".pdf":
        return pdf_structure(path)
    if path.suffix.lower() in IMAGE_FORMATS:
        return image_structure(path)
    return {}
