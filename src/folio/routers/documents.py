from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from folio.documents import SUPPORTED, TEMPLATE_FORMATS
from folio.routers.dependencies import RuntimeDep
from folio.services.classification import submit_classification as enqueue_classification
from folio.services.documents import (
    annotation_export_file,
    export_target_annotations,
    list_session_document_groups,
    read_document_page,
    render_target_page_file,
    render_target_pages,
    set_document_role,
    upload_document,
)
from folio.services.imports import ImportsBusy
from folio.services.runtime import JobQueueFull

router = APIRouter(prefix="/api/workspaces/{workspace}")


class ClassifyInput(BaseModel):
    document_ids: list[str] | None = None


class RoleUpdateInput(BaseModel):
    role: Literal["source", "template"]


class AnnotationCreateInput(BaseModel):
    target_kind: Literal["document", "artifact"] = "document"
    target_id: str = Field(min_length=1, max_length=128)
    address: str = Field(default="", max_length=256)
    page: int | None = Field(default=None, ge=1)
    bbox: dict[str, float] | None = None
    content: str = Field(min_length=1, max_length=4000)
    quote: str = Field(default="", max_length=1000)
    color: Literal["amber", "blue", "green", "rose"] = "amber"


class AnnotationPatchInput(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=4000)
    status: Literal["open", "resolved"] | None = None
    color: Literal["amber", "blue", "green", "rose"] | None = None


class AnnotationExportInput(BaseModel):
    target_kind: Literal["document", "artifact"] = "document"
    target_id: str = Field(min_length=1, max_length=128)


@router.get("/documents")
def list_documents(workspace: str, runtime: RuntimeDep):
    runtime.store.workspace(workspace)
    return runtime.store.documents(workspace)


@router.get("/documents/sessions")
def list_documents_by_session(workspace: str, runtime: RuntimeDep):
    return list_session_document_groups(runtime.store, workspace)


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
        raise HTTPException(415, "仅支持上传 .docx、.xlsx、.md、.txt、.pdf、.png、.jpg、.jpeg 文件")
    content = await file.read(runtime.max_upload_bytes + 1)
    if len(content) > runtime.max_upload_bytes:
        raise HTTPException(413, "文件体积超出限制")
    return await run_in_threadpool(
        upload_document, store, workspace, name, role, content, operation_id
    )


@router.post("/documents/batch", status_code=201)
async def upload_batch(
    workspace: str,
    runtime: RuntimeDep,
    files: list[UploadFile] = File(...),
    role: Literal["source", "template"] = Form("source"),
    operation_ids: list[str] = Form(default=[]),
):
    store = runtime.store
    await run_in_threadpool(store.workspace, workspace)
    allowed = TEMPLATE_FORMATS if role == "template" else SUPPORTED
    results = []
    for idx, file in enumerate(files):
        name = Path((file.filename or "file").replace("\\", "/")).name
        suffix = Path(name).suffix.lower()
        op_id = (
            operation_ids[idx].strip()
            if idx < len(operation_ids) and operation_ids[idx].strip()
            else None
        )
        if op_id is not None and len(op_id) > 200:
            results.append({"ok": False, "error": "操作标识长度超出限制"})
            continue
        if suffix not in allowed:
            msg = (
                "待填表格仅支持 .docx、.xlsx"
                if role == "template"
                else "不支持的文件格式（仅支持 .docx、.xlsx、.md、.txt、.pdf、.png、.jpg、.jpeg）"
            )
            results.append({"ok": False, "error": msg})
            continue
        content = await file.read(runtime.max_upload_bytes + 1)
        if not content:
            results.append({"ok": False, "error": "文件为空，无法上传"})
            continue
        if len(content) > runtime.max_upload_bytes:
            results.append({"ok": False, "error": "文件体积超出限制"})
            continue
        try:
            doc = await run_in_threadpool(
                upload_document, store, workspace, name, role, content, op_id
            )
            results.append({"ok": True, "document": doc})
        except ValueError as exc:
            results.append({"ok": False, "error": str(exc)})
    return {"results": results}


@router.post("/documents/imports", status_code=202)
async def import_document(
    workspace: str,
    runtime: RuntimeDep,
    request: Request,
    name: str = Query(min_length=1, max_length=255),
    role: Literal["source", "template"] = Query("source"),
    operation_id: str = Query(min_length=1, max_length=200),
):
    await run_in_threadpool(runtime.store.workspace, workspace)
    # Query parameters are already URL-decoded by the framework.
    name = Path(name.replace("\\", "/")).name
    suffix = Path(name).suffix.lower()
    if suffix not in (TEMPLATE_FORMATS if role == "template" else SUPPORTED):
        raise HTTPException(415, "不支持此文件格式")
    limit = runtime.max_upload_bytes
    length = request.headers.get("content-length", "")
    if length.isascii() and length.isdecimal() and int(length) > limit:
        raise HTTPException(413, "文件体积超出限制")
    spool_limit = 8 * 1024 * 1024
    file = SpooledTemporaryFile(max_size=spool_limit)
    size = 0
    handed_off = False
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise HTTPException(413, "文件体积超出限制")
            if chunk:
                if size <= spool_limit:
                    file.write(chunk)
                else:
                    await run_in_threadpool(file.write, chunk)
        if not size:
            raise HTTPException(422, "文件为空，无法上传")
        result = runtime.imports.submit(workspace, name, role, file, size, operation_id)
        handed_off = True
        return result
    except ImportsBusy as exc:
        raise HTTPException(429, str(exc)) from exc
    finally:
        if not handed_off:
            file.close()


@router.get("/documents/imports/{job_id}")
def import_status(workspace: str, job_id: str, runtime: RuntimeDep):
    runtime.store.workspace(workspace)
    return runtime.imports.get(workspace, job_id)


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
    suffix = Path(document["path"]).suffix.lower()
    inline_types = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }
    if inline and suffix in inline_types:
        return FileResponse(
            document["path"],
            filename=document["name"],
            media_type=inline_types[suffix],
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


@router.get("/documents/{document_id}/render")
def render_document(
    workspace: str, document_id: str, runtime: RuntimeDep, dpi: int = 150, max_pages: int = 20
):
    return render_target_pages(
        runtime.store, workspace, "document", document_id, dpi=dpi, max_pages=max_pages
    )


@router.get("/documents/{document_id}/pages/{page}")
def render_document_page(
    workspace: str,
    document_id: str,
    page: int,
    runtime: RuntimeDep,
    dpi: int = 150,
    max_pages: int = 20,
):
    image = render_target_page_file(
        runtime.store, workspace, "document", document_id, page, dpi=dpi, max_pages=max_pages
    )
    return FileResponse(
        image, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"}
    )


@router.get("/annotations")
def list_annotations(
    workspace: str,
    runtime: RuntimeDep,
    target_kind: Literal["document", "artifact"] = "document",
    target_id: str = Query(min_length=1, max_length=128),
):
    return runtime.store.annotations(workspace, target_kind, target_id)


@router.post("/annotations", status_code=201)
def create_annotation(workspace: str, body: AnnotationCreateInput, runtime: RuntimeDep):
    return runtime.store.add_annotation(
        workspace,
        body.target_kind,
        body.target_id,
        body.address,
        body.content,
        page=body.page,
        bbox=body.bbox,
        quote=body.quote,
        color=body.color,
    )


@router.patch("/annotations/{annotation_id}")
def update_annotation(
    workspace: str, annotation_id: str, body: AnnotationPatchInput, runtime: RuntimeDep
):
    return runtime.store.update_annotation(
        workspace,
        annotation_id,
        content=body.content,
        status=body.status,
        color=body.color,
    )


@router.delete("/annotations/{annotation_id}")
def delete_annotation(workspace: str, annotation_id: str, runtime: RuntimeDep):
    runtime.store.delete_annotation(workspace, annotation_id)
    return {"id": annotation_id, "deleted": annotation_id}


@router.post("/annotations/export", status_code=201)
def export_annotations(workspace: str, body: AnnotationExportInput, runtime: RuntimeDep):
    return export_target_annotations(runtime.store, workspace, body.target_kind, body.target_id)


@router.get("/annotations/exports/{filename}")
def download_annotation_export(
    workspace: str, filename: str, runtime: RuntimeDep, name: str | None = None
):
    path = annotation_export_file(runtime.store, workspace, filename)
    download_name = Path(name).name if name else path.name
    return FileResponse(path, filename=download_name)
