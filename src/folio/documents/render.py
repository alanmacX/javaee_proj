"""Visual page rendering (.pdf / .docx / .xlsx -> PNG) for preview and inspection."""

import shutil
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path
from threading import Lock

RENDER_FORMATS = frozenset({".pdf", ".docx", ".xlsx"})
_RENDER_LOCKS: dict[str, Lock] = {}
_RENDER_LOCKS_GUARD = Lock()


def _lock_for(key: str) -> Lock:
    with _RENDER_LOCKS_GUARD:
        lock = _RENDER_LOCKS.get(key)
        if lock is None:
            lock = Lock()
            _RENDER_LOCKS[key] = lock
        return lock


def render_available() -> dict[str, bool]:
    return {
        "pdf": shutil.which("pdftoppm") is not None,
        "office": shutil.which("soffice") is not None and shutil.which("pdftoppm") is not None,
    }


def _file_digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _run_checked(cmd: list[str], *, timeout: int = 60, failure_msg: str) -> None:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(failure_msg) from exc
    if proc.returncode != 0:
        raise ValueError(failure_msg)


def render_document_pages(
    path: Path, cache_root: Path, *, dpi: int = 150, max_pages: int = 20
) -> list[Path]:
    """Render pages of .pdf, .docx, or .xlsx to cached PNG files and return sorted page paths."""
    suffix = path.suffix.lower()
    if suffix not in RENDER_FORMATS:
        raise ValueError("仅支持渲染 .pdf、.docx、.xlsx 文件")
    if not path.is_file():
        raise ValueError("源文件不存在，无法渲染")
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm is None:
        raise ValueError("当前环境未安装 pdftoppm，无法渲染页面图像")
    soffice = shutil.which("soffice")
    if suffix != ".pdf" and soffice is None:
        raise ValueError("当前环境未安装 LibreOffice (soffice)，无法渲染 Office 页面")

    dpi = max(72, min(240, dpi))
    max_pages = max(1, min(50, max_pages))
    cache_key = f"{_file_digest(path)}_{dpi}_{max_pages}"
    target_dir = cache_root / cache_key
    marker = target_dir / ".done"

    with _lock_for(cache_key):
        if marker.is_file():
            cached = sorted(target_dir.glob("page-*.png"))
            if cached:
                return cached
        target_dir.mkdir(parents=True, exist_ok=True)
        for stale in target_dir.glob("page-*.png"):
            stale.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pdf_source = path
            if suffix != ".pdf":
                profile_dir = tmp_path / "lo_profile"
                pdf_dir = tmp_path / "pdf"
                pdf_dir.mkdir(parents=True, exist_ok=True)
                _run_checked(
                    [
                        soffice,
                        "--headless",
                        "--norestore",
                        f"-env:UserInstallation={profile_dir.as_uri()}",
                        "--convert-to",
                        "pdf",
                        "--outdir",
                        str(pdf_dir),
                        str(path),
                    ],
                    timeout=60,
                    failure_msg="文档转 PDF 渲染失败",
                )
                candidates = list(pdf_dir.glob("*.pdf"))
                if not candidates:
                    raise ValueError("文档转 PDF 渲染未生成输出")
                pdf_source = candidates[0]

            out_prefix = tmp_path / "page"
            _run_checked(
                [
                    pdftoppm,
                    "-png",
                    "-r",
                    str(dpi),
                    "-f",
                    "1",
                    "-l",
                    str(max_pages),
                    str(pdf_source),
                    str(out_prefix),
                ],
                timeout=60,
                failure_msg="PDF 转 PNG 页面渲染失败",
            )
            rendered = sorted(tmp_path.glob("page-*.png"))
            if not rendered:
                raise ValueError("未生成渲染页面")
            pages: list[Path] = []
            for idx, src in enumerate(rendered, 1):
                dest = target_dir / f"page-{idx:04d}.png"
                shutil.copy2(src, dest)
                pages.append(dest)
        marker.write_text("ok", encoding="utf-8")
        return pages
