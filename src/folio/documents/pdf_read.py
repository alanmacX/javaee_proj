import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from time import monotonic

from pypdf import PdfReader, apply_configuration
from pypdf.errors import LimitReachedError, PdfReadError

from folio.documents.pdf_forms import read_pdf_form_fields

MAX_PDF_PAGES = 500
MAX_PDF_PARSE_SECONDS = 15.0
_MAX_STREAM_BYTES = 20 * 1024 * 1024
_BLOCK_CHARS = 2_000


def _page_blocks(text: str) -> Iterator[str]:
    start = 0
    while start < len(text):
        end = min(start + _BLOCK_CHARS, len(text))
        if end < len(text):
            newline = text.rfind("\n", start + _BLOCK_CHARS // 2, end)
            if newline != -1:
                end = newline + 1
        yield text[start:end]
        start = end


def read_pdf(path: Path, add: Callable[[str, str], None], max_text: int) -> None:
    """Index the PDF text layer using physical page numbers and stable block offsets."""
    remaining = max_text
    visited = 0

    def count_text(text, *_):
        nonlocal visited
        visited += len(text)
        if visited > remaining:
            raise ValueError("PDF 字数超出解析上限")

    try:
        with (
            apply_configuration(
                page_tree_maximum_entries=2 * MAX_PDF_PAGES + 1,
                maximum_declared_stream_length=_MAX_STREAM_BYTES,
                array_based_stream_maximum_output_length=_MAX_STREAM_BYTES,
                zlib_maximum_output_length=_MAX_STREAM_BYTES,
                lzw_maximum_output_length=_MAX_STREAM_BYTES,
                run_length_maximum_output_length=_MAX_STREAM_BYTES,
                brotli_maximum_output_length=_MAX_STREAM_BYTES,
                stream_decoding_work_maximum_length=2 * _MAX_STREAM_BYTES,
                stream_parsing_work_maximum_count=1_000_000,
            ),
            path.open("rb") as file,
        ):
            if file.read(5) != b"%PDF-":
                raise ValueError("无效的 PDF 文件头")
            file.seek(0)
            with PdfReader(file) as reader:
                if reader.is_encrypted:
                    raise ValueError("请先移除 PDF 密码保护再上传")
                total_pages = len(reader.pages)
                if total_pages > MAX_PDF_PAGES:
                    raise ValueError(f"PDF 页数超过 {MAX_PDF_PAGES} 页上限")
                pdftotext_bin = shutil.which("pdftotext")
                if pdftotext_bin and (total_pages >= 5 or path.stat().st_size >= 512 * 1024):
                    try:
                        proc = subprocess.run(
                            [pdftotext_bin, "-q", "-enc", "UTF-8", str(path), "-"],
                            capture_output=True,
                            timeout=MAX_PDF_PARSE_SECONDS,
                            check=True,
                        )
                        raw_text = proc.stdout.decode("utf-8", errors="replace")
                        pages_text = raw_text.split("\f")
                        if pages_text and pages_text[-1] == "":
                            pages_text.pop()
                        if sum(len(t) for t in pages_text) > max_text:
                            raise ValueError("PDF 字数超出解析上限")
                        for page_num, page_text in enumerate(pages_text, 1):
                            for block_num, block in enumerate(_page_blocks(page_text.strip())):
                                add(f"page:{page_num}/block:{block_num}", block)
                        return
                    except ValueError:
                        raise
                    except Exception:
                        pass
                started = monotonic()
                for page_num, page in enumerate(reader.pages, 1):
                    if monotonic() - started >= MAX_PDF_PARSE_SECONDS:
                        break
                    visited = 0
                    try:
                        text = page.extract_text(visitor_text=count_text)
                    except (LimitReachedError, PdfReadError):
                        continue
                    # The parser can swallow visitor exceptions inside embedded form objects.
                    if max(visited, len(text)) > remaining:
                        raise ValueError("PDF 字数超出解析上限")
                    remaining -= len(text)
                    for block_num, block in enumerate(_page_blocks(text.strip())):
                        add(f"page:{page_num}/block:{block_num}", block)
    except LimitReachedError as exc:
        raise ValueError("PDF 结构或内容超出解析上限") from exc


def pdf_structure(path: Path) -> dict:
    """Return compact per-page structural summary (page count and text presence) for a PDF."""
    try:
        with (
            apply_configuration(
                page_tree_maximum_entries=2 * MAX_PDF_PAGES + 1,
                maximum_declared_stream_length=_MAX_STREAM_BYTES,
                array_based_stream_maximum_output_length=_MAX_STREAM_BYTES,
                zlib_maximum_output_length=_MAX_STREAM_BYTES,
                lzw_maximum_output_length=_MAX_STREAM_BYTES,
                run_length_maximum_output_length=_MAX_STREAM_BYTES,
                brotli_maximum_output_length=_MAX_STREAM_BYTES,
                stream_decoding_work_maximum_length=2 * _MAX_STREAM_BYTES,
                stream_parsing_work_maximum_count=1_000_000,
            ),
            path.open("rb") as file,
        ):
            if file.read(5) != b"%PDF-":
                raise ValueError("无效的 PDF 文件头")
            file.seek(0)
            with PdfReader(file) as reader:
                if reader.is_encrypted:
                    raise ValueError("请先移除 PDF 密码保护再上传")
                total = len(reader.pages)
                if total > MAX_PDF_PAGES:
                    raise ValueError(f"PDF 页数超过 {MAX_PDF_PAGES} 页上限")
                pages = []
                pdftotext_bin = shutil.which("pdftotext")
                if pdftotext_bin and (total >= 5 or path.stat().st_size >= 512 * 1024):
                    try:
                        proc = subprocess.run(
                            [
                                pdftotext_bin, "-q", "-f", "1", "-l", "200",
                                "-enc", "UTF-8", str(path), "-",
                            ],
                            capture_output=True,
                            timeout=MAX_PDF_PARSE_SECONDS,
                            check=True,
                        )
                        raw_text = proc.stdout.decode("utf-8", errors="replace")
                        pages_text = raw_text.split("\f")
                        if pages_text and pages_text[-1] == "":
                            pages_text.pop()
                        for page_num, text in enumerate(pages_text[:200], 1):
                            pages.append(
                                {
                                    "page": page_num,
                                    "chars": len(text),
                                    "has_text": bool(text.strip()),
                                }
                            )
                        form_fields = read_pdf_form_fields(path)
                        return {
                            "page_count": total,
                            "pages": pages,
                            "truncated": total > len(pages),
                            **({"form_fields": form_fields} if form_fields else {}),
                        }
                    except Exception:
                        pages = []
                started = monotonic()
                for page_num, page in enumerate(reader.pages[:200], 1):
                    if monotonic() - started >= MAX_PDF_PARSE_SECONDS:
                        break
                    try:
                        text = page.extract_text() or ""
                    except (LimitReachedError, PdfReadError):
                        text = ""
                    pages.append(
                        {
                            "page": page_num,
                            "chars": len(text),
                            "has_text": bool(text.strip()),
                        }
                    )
                form_fields = read_pdf_form_fields(path)
                return {
                    "page_count": total,
                    "pages": pages,
                    "truncated": total > len(pages),
                    **({"form_fields": form_fields} if form_fields else {}),
                }
    except LimitReachedError as exc:
        raise ValueError("PDF 结构或内容超出解析上限") from exc
