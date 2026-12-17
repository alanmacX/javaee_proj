import logging
import re
from pathlib import Path
from time import perf_counter
from typing import BinaryIO, Literal

from folio.documents.annotations import export_annotated_copy
from folio.documents.render import RENDER_FORMATS, render_available, render_document_pages
from folio.errors import NotFoundError
from folio.store import Store, uid
from folio.tools import DocumentTools

logger = logging.getLogger(__name__)
_EXPORT_FILE_RE = re.compile(r"^[0-9a-f]{32}\.(?:pdf|docx|xlsx|md|txt)$")


def upload_document(
    store: Store, workspace: str, name: str, role: str, content: bytes | BinaryIO,
    operation_id: str | None = None,
    *, size: int | None = None,
):
    started_at = perf_counter()
    logger.info(
        "Upload parse started workspace=%s file=%r role=%s bytes=%d",
        workspace,
        name,
        role,
        len(content) if isinstance(content, bytes) else size,
    )
    try:
        document = store.add_document(workspace, name, role, content, operation_id=operation_id)
    except Exception as exc:
        logger.warning(
            "Upload parse failed workspace=%s error_type=%s duration_ms=%.1f",
            workspace,
            type(exc).__name__,
            (perf_counter() - started_at) * 1000,
        )
        if isinstance(exc, (NotFoundError, ValueError)):
            raise
        raise ValueError("无法解析该文件，请确认文件未损坏且未加密") from exc
    logger.info(
        "Upload parse completed workspace=%s file=%r document_id=%s blocks=%d duration_ms=%.1f",
        workspace,
        name,
        document["id"],
        document["block_count"],
        (perf_counter() - started_at) * 1000,
    )
    return document


def read_document_page(
    store: Store, workspace: str, document_id: str, offset: int, limit: int, address: str | None
):
    if address:
        blocks = store.document(workspace, document_id)["blocks"]
        offset = next((i for i, b in enumerate(blocks) if b["address"] == address), offset)
    if offset < 0:
        raise ValueError("offset 须大于或等于 0")
    limit = max(1, min(100, limit))
    return DocumentTools(store, workspace, "").read(document_id, offset, limit)


def set_document_role(store: Store, workspace: str, document_id: str, role: str) -> dict:
    return store.update_document_role(workspace, document_id, role)


def _target_file(
    store: Store, workspace: str, kind: Literal["document", "artifact"], target_id: str
):
    if kind == "artifact":
        item = store.artifact(workspace, target_id)
        return Path(item["path"]), item["name"]
    item = store.document(workspace, target_id, with_blocks=False)
    if item["role"] == "archived":
        raise NotFoundError("未找到该文档")
    return Path(item["path"]), item["name"]


def render_target_pages(
    store: Store,
    workspace: str,
    kind: Literal["document", "artifact"],
    target_id: str,
    *,
    dpi: int = 150,
    max_pages: int = 20,
) -> dict:
    path, name = _target_file(store, workspace, kind, target_id)
    suffix = path.suffix.lower()
    if suffix not in RENDER_FORMATS:
        return {
            "supported": False,
            "page_count": 0,
            "pages": [],
            "availability": render_available(),
        }
    pages = render_document_pages(
        path, store.root / workspace / "render_cache", dpi=dpi, max_pages=max_pages
    )
    prefix = "artifacts" if kind == "artifact" else "documents"
    return {
        "supported": True,
        "name": name,
        "page_count": len(pages),
        "pages": [
            {
                "page": idx,
                "url": f"/api/workspaces/{workspace}/{prefix}/{target_id}/pages/{idx}",
            }
            for idx in range(1, len(pages) + 1)
        ],
        "availability": render_available(),
    }


def render_target_page_file(
    store: Store,
    workspace: str,
    kind: Literal["document", "artifact"],
    target_id: str,
    page: int,
    *,
    dpi: int = 150,
    max_pages: int = 20,
) -> Path:
    if page < 1:
        raise ValueError("页码须大于或等于 1")
    path, _ = _target_file(store, workspace, kind, target_id)
    pages = render_document_pages(
        path, store.root / workspace / "render_cache", dpi=dpi, max_pages=max_pages
    )
    if page > len(pages):
        raise NotFoundError("未找到该页面图像")
    return pages[page - 1]


def export_target_annotations(
    store: Store,
    workspace: str,
    kind: Literal["document", "artifact"],
    target_id: str,
) -> dict:
    path, name = _target_file(store, workspace, kind, target_id)
    items = store.annotations(workspace, kind, target_id)
    if not items:
        raise ValueError("当前文档暂无可导出的批注")
    export_id = uid()
    suffix = path.suffix.lower()
    export_dir = store.root / workspace / "annotation_exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{export_id}{suffix}"
    output = export_dir / filename
    try:
        operations = export_annotated_copy(path, output, items)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    display_name = f"{Path(name).stem} · 已批注{suffix}"
    return {
        "id": export_id,
        "name": display_name,
        "file": filename,
        "annotation_count": len(items),
        "operations": operations,
        "download_url": (
            f"/api/workspaces/{workspace}/annotations/exports/{filename}"
            f"?name={display_name}"
        ),
    }


def annotation_export_file(store: Store, workspace: str, filename: str) -> Path:
    store.workspace(workspace)
    clean = Path(filename).name
    if clean != filename or not _EXPORT_FILE_RE.fullmatch(clean):
        raise NotFoundError("未找到导出的批注文件")
    target = store.root / workspace / "annotation_exports" / clean
    if not target.is_file():
        raise NotFoundError("未找到导出的批注文件")
    return target
