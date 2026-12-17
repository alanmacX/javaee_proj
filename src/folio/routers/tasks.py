from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, StrictBool, StrictFloat, StrictInt, StrictStr

from folio.config import ThinkingMode
from folio.errors import ArtifactSuperseded
from folio.routers.dependencies import RuntimeDep
from folio.services.artifacts import edit_artifact, task_detail
from folio.services.artifacts import read_artifact as artifact_preview
from folio.services.delivery import download_check
from folio.services.documents import render_target_page_file, render_target_pages
from folio.services.runtime import JobQueueFull
from folio.services.task_events import task_event_stream
from folio.services.tasks import ModelNotConfigured, resume_file_write, resume_session_link
from folio.services.tasks import submit_task as enqueue_task
from folio.services.trace import event_references

router = APIRouter(prefix="/api/workspaces/{workspace}")


class TaskInput(BaseModel):
    instruction: str = Field(min_length=1, max_length=12000)
    template_id: str | None = None
    conversation_id: str | None = None
    clear_template: bool = False
    base_artifact_id: str | None = None
    allow_memory: bool = False
    thinking_mode: ThinkingMode | None = None
    operation_id: str | None = Field(default=None, min_length=1, max_length=200)
    supplementary_document_ids: list[str] = Field(default_factory=list, max_length=100)
    annotation_ids: list[str] = Field(default_factory=list, max_length=20)


class InteractionDecision(BaseModel):
    id: int = Field(gt=0)
    approved: StrictBool


class ArtifactCellEdit(BaseModel):
    address: str = Field(min_length=1, max_length=256)
    value: StrictStr | StrictInt | StrictFloat | StrictBool
    placeholder: str = ""
    slot_index: int | None = Field(default=None, ge=0, strict=True)


class ArtifactEditInput(BaseModel):
    edits: list[ArtifactCellEdit] = Field(default_factory=list)
    resolved_missing: list[str] = Field(default_factory=list)


@router.post("/tasks", status_code=202)
def submit_task(workspace: str, body: TaskInput, runtime: RuntimeDep):
    try:
        return enqueue_task(
            runtime,
            workspace,
            body.instruction,
            body.template_id,
            body.conversation_id,
            body.clear_template,
            base_artifact_id=body.base_artifact_id,
            allow_memory=body.allow_memory, thinking_mode=body.thinking_mode,
            operation_id=body.operation_id,
            supplementary_document_ids=body.supplementary_document_ids,
            annotation_ids=body.annotation_ids,
        )
    except ModelNotConfigured as exc:
        raise HTTPException(503, str(exc)) from exc
    except JobQueueFull as exc:
        raise HTTPException(429, str(exc)) from exc


@router.get("/tasks")
def active_tasks(workspace: str, runtime: RuntimeDep):
    return runtime.store.active_tasks(workspace)


@router.get("/tasks/{task_id}")
def get_task(workspace: str, task_id: str, runtime: RuntimeDep):
    return task_detail(runtime.store, workspace, task_id)


@router.post("/tasks/{task_id}/file-confirmation", status_code=202)
def confirm_files(workspace: str, task_id: str, body: InteractionDecision, runtime: RuntimeDep):
    try:
        resume_file_write(runtime, workspace, task_id, body.id, body.approved)
    except JobQueueFull as exc:
        raise HTTPException(429, str(exc)) from exc
    return task_detail(runtime.store, workspace, task_id)


@router.post("/tasks/{task_id}/session-confirmation", status_code=202)
def confirm_sessions(workspace: str, task_id: str, body: InteractionDecision, runtime: RuntimeDep):
    try:
        resume_session_link(runtime, workspace, task_id, body.id, body.approved)
    except JobQueueFull as exc:
        raise HTTPException(429, str(exc)) from exc
    return task_detail(runtime.store, workspace, task_id)


@router.post("/tasks/{task_id}/memory-confirmation")
def confirm_memory(workspace: str, task_id: str, body: InteractionDecision, runtime: RuntimeDep):
    runtime.decide_memory(workspace, task_id, body.id, body.approved)
    return task_detail(runtime.store, workspace, task_id)


@router.post("/tasks/{task_id}/cancel")
def cancel_task(workspace: str, task_id: str, runtime: RuntimeDep):
    runtime.request_task_cancel(workspace, task_id)
    return task_detail(runtime.store, workspace, task_id)


@router.post("/tasks/{task_id}/recover", status_code=202)
def recover_task(workspace: str, task_id: str, runtime: RuntimeDep):
    try:
        return runtime.retry_task_recovery(workspace, task_id)
    except JobQueueFull as exc:
        raise HTTPException(429, str(exc)) from exc


@router.get("/tasks/{task_id}/stream")
async def stream_task(
    workspace: str, task_id: str, request: Request, runtime: RuntimeDep, after: int = 0
):
    stream = await task_event_stream(
        runtime, workspace, task_id, after, request.headers.get("last-event-id", "")
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/tasks/{task_id}/events")
def events(workspace: str, task_id: str, runtime: RuntimeDep, after: int = 0):
    runtime.store.task(workspace, task_id)
    return event_references(
        runtime.store, workspace, runtime.store.events(workspace, task_id, after)
    )


@router.get("/artifacts/{artifact_id}/download")
def download(workspace: str, artifact_id: str, runtime: RuntimeDep):
    artifact = runtime.store.artifact(workspace, artifact_id)
    return FileResponse(artifact["path"], filename=artifact["name"])


@router.get("/artifacts/{artifact_id}/download-check")
def check_download(workspace: str, artifact_id: str, runtime: RuntimeDep):
    return download_check(runtime.store, workspace, artifact_id)


@router.get("/artifacts/{artifact_id}")
def read_artifact(
    workspace: str, artifact_id: str, runtime: RuntimeDep, offset: int = 0, limit: int = 60
):
    return artifact_preview(runtime.store, workspace, artifact_id, offset, limit)


@router.get("/artifacts/{artifact_id}/render")
def render_artifact(
    workspace: str, artifact_id: str, runtime: RuntimeDep, dpi: int = 150, max_pages: int = 20
):
    return render_target_pages(
        runtime.store, workspace, "artifact", artifact_id, dpi=dpi, max_pages=max_pages
    )


@router.get("/artifacts/{artifact_id}/pages/{page}")
def render_artifact_page(
    workspace: str,
    artifact_id: str,
    page: int,
    runtime: RuntimeDep,
    dpi: int = 150,
    max_pages: int = 20,
):
    image = render_target_page_file(
        runtime.store, workspace, "artifact", artifact_id, page, dpi=dpi, max_pages=max_pages
    )
    return FileResponse(
        image, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"}
    )


@router.post("/artifacts/{artifact_id}/edit", status_code=201)
def save_artifact_edit(
    workspace: str, artifact_id: str, body: ArtifactEditInput, runtime: RuntimeDep
):
    try:
        return edit_artifact(
            runtime.store,
            workspace,
            artifact_id,
            [edit.model_dump() for edit in body.edits],
            body.resolved_missing,
        )
    except ArtifactSuperseded as exc:
        raise HTTPException(409, str(exc)) from exc
