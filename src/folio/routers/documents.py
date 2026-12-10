from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from folio.documents import SUPPORTED
from folio.routers.dependencies import RuntimeDep
from folio.services.classification import submit_classification as enqueue_classification
from folio.services.documents import read_document_page, set_document_role, upload_document
from folio.services.runtime import JobQueueFull

router = APIRouter(prefix="/api/workspaces/{workspace}")


class ClassifyInput(BaseModel):
    document_ids: list[str] | None = None


class RoleUpdateInput(BaseModel):
    role: Literal["source", "template"]


@router.get("/documents")
def list_documents(workspace: str, runtime: RuntimeDep):
    runtime.store.workspace(workspace)
    return runtime.store.documents(workspace)


@router.post("/documents", status_code=201)
async def upload(
    workspace: str,
    runtime: RuntimeDep,
    file: UploadFile = File(...),
    role: Literal["source", "template"] = Form("source"),
    operation_id: str | None = Form(None, min_length=1, max_length=200),
):
    store = runtime.store
    await run_in_threadpool(store.workspace, workspace)
    name = Path(file.filename or "file").name
    suffix = Path(name).suffix.lower()
    if suffix not in SUPPORTED:
        raise HTTPException(415, "仅支持上传 .docx、.xlsx、.md、.txt、.pdf 文件")
    content = await file.read(runtime.max_upload_bytes + 1)
    if len(content) > runtime.max_upload_bytes:
        raise HTTPException(413, "文件体积超出限制")
    return await run_in_threadpool(
        upload_document, store, workspace, name, role, content, operation_id
    )


@router.get("/documents/{document_id}")
def read_document(
    workspace: str,
    document_id: str,
    runtime: RuntimeDep,
    offset: int = 0,
    limit: int = 60,
    address: str | None = None,
):
    return read_document_page(runtime.store, workspace, document_id, offset, limit, address)


@router.get("/documents/{document_id}/download")
def download_document(workspace: str, document_id: str, runtime: RuntimeDep, inline: bool = False):
    document = runtime.store.document(workspace, document_id, with_blocks=False)
    if inline and Path(document["path"]).suffix == ".pdf":
        return FileResponse(
            document["path"],
            filename=document["name"],
            media_type="application/pdf",
            content_disposition_type="inline",
            headers={"X-Content-Type-Options": "nosniff"},
        )
    return FileResponse(document["path"], filename=document["name"])


@router.patch("/documents/{document_id}")
def update_document_role(
    workspace: str, document_id: str, body: RoleUpdateInput, runtime: RuntimeDep
):
    return set_document_role(runtime.store, workspace, document_id, body.role)


@router.delete("/documents/{document_id}")
def delete_document(workspace: str, document_id: str, runtime: RuntimeDep):
    runtime.store.archive_document(workspace, document_id)
    return {"id": document_id, "deleted": document_id}


@router.post("/classify", status_code=202)
def submit_classification(workspace: str, runtime: RuntimeDep, body: ClassifyInput | None = None):
    """Async intelligent document classification and data-type recognition API."""
    try:
        return enqueue_classification(runtime, workspace, body.document_ids if body else None)
    except JobQueueFull as exc:
        raise HTTPException(429, str(exc)) from exc


@router.get("/classify")
def active_classification(workspace: str, runtime: RuntimeDep):
    return runtime.store.active_classification(workspace)


@router.get("/classify/{job_id}")
def get_classification(workspace: str, job_id: str, runtime: RuntimeDep):
    return runtime.store.classification(workspace, job_id)
