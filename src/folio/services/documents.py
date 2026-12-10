import logging
from time import perf_counter

from folio.errors import NotFoundError
from folio.store import Store
from folio.tools import DocumentTools

logger = logging.getLogger(__name__)


def upload_document(
    store: Store, workspace: str, name: str, role: str, content: bytes,
    operation_id: str | None = None,
):
    started_at = perf_counter()
    logger.info(
        "Upload parse started workspace=%s file=%r role=%s bytes=%d",
        workspace,
        name,
        role,
        len(content),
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
