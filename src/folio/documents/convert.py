"""Office -> PDF conversion and multi-format PDF assembly (.pdf / .docx / .xlsx / images)."""

import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from folio.documents.image_read import IMAGE_FORMATS, image_to_pdf_bytes

OFFICE_CONVERT_FORMATS = frozenset({".docx", ".xlsx"})
MAX_ASSEMBLED_PAGES = 500


def office_to_pdf(source: Path, output_pdf: Path, *, timeout: int = 90) -> Path:
    """Convert a .docx or .xlsx file to PDF using headless LibreOffice (soffice)."""
    suffix = source.suffix.lower()
    if suffix not in OFFICE_CONVERT_FORMATS:
        raise ValueError(f"仅支持将 .docx、.xlsx 转换为 PDF：{source.name}")
    if not source.is_file():
        raise ValueError(f"源文件不存在：{source.name}")
    soffice = shutil.which("soffice")
    if soffice is None:
        raise ValueError("当前环境未安装 LibreOffice (soffice)，无法将 Office 文档转换为 PDF")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        try:
            proc = subprocess.run(
                [
                    soffice,
                    "--headless",
                    "--norestore",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(tmp_dir),
                    str(source),
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"转换 PDF 失败或超时：{source.name}") from exc
        if proc.returncode != 0:
            raise ValueError(f"LibreOffice 转换 PDF 失败：{source.name}")
        converted = tmp_dir / f"{source.stem}.pdf"
        if not converted.is_file():
            pdfs = sorted(tmp_dir.glob("*.pdf"))
            if not pdfs:
                raise ValueError(f"未生成转换后的 PDF 文件：{source.name}")
            converted = pdfs[0]
        reader = PdfReader(converted)
        if not reader.pages:
            raise ValueError(f"转换生成的 PDF 不包含有效页面：{source.name}")
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(converted), str(output_pdf))
    return output_pdf


def _source_as_pdf_reader(path: Path, name: str, tmp_dir: Path) -> PdfReader:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError(f"请先移除 PDF 密码保护：「{name}」")
        if not reader.pages:
            raise ValueError(f"PDF 文件不包含有效页面：「{name}」")
        return reader
    if suffix in OFFICE_CONVERT_FORMATS:
        converted = tmp_dir / f"{len(list(tmp_dir.glob('*.pdf')))}_{path.stem}.pdf"
        office_to_pdf(path, converted)
        reader = PdfReader(converted)
        if not reader.pages:
            raise ValueError(f"转换后的 PDF 不包含有效页面：「{name}」")
        return reader
    if suffix in IMAGE_FORMATS:
        pdf_bytes = image_to_pdf_bytes(path)
        return PdfReader(BytesIO(pdf_bytes))
    raise ValueError(f"不支持合并为 PDF 的格式：「{name}」")


def assemble_pdf(
    sources: list[tuple[Path, str, list[int] | None]],
    output_pdf: Path,
) -> tuple[list[str], int]:
    """Assemble PDFs, Office docs (.docx/.xlsx), and images into one verified PDF."""
    if not sources:
        raise ValueError("请提供至少一个待合并文档")
    writer = PdfWriter()
    operations: list[str] = []
    expected_total = 0

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for path, name, keep_pages in sources:
            reader = _source_as_pdf_reader(path, name, tmp_dir)
            total = len(reader.pages)
            if keep_pages is not None:
                if not keep_pages:
                    raise ValueError(f"keep_pages 不能为空：「{name}」")
                if any(p < 1 or p > total for p in keep_pages):
                    raise ValueError(f"提取页码超出范围（1–{total}）：「{name}」")
                selected = list(keep_pages)
            else:
                selected = list(range(1, total + 1))
            expected_total += len(selected)
            if expected_total > MAX_ASSEMBLED_PAGES:
                raise ValueError(f"合并后 PDF 总页数超过 {MAX_ASSEMBLED_PAGES} 页上限")
            for page_num in selected:
                writer.add_page(reader.pages[page_num - 1])
            if keep_pages is not None:
                operations.append(
                    f"加入「{name}」第 {', '.join(map(str, selected))} 页（{len(selected)} 页）"
                )
            else:
                operations.append(f"加入「{name}」（{len(selected)} 页）")

    with output_pdf.open("wb") as handle:
        writer.write(handle)
    verified = PdfReader(output_pdf)
    if len(verified.pages) != expected_total:
        raise ValueError("PDF 合并回读校验失败")
    return operations, expected_total
