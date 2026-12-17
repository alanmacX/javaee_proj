from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from folio.routers.dependencies import RuntimeDep
from folio.routers.workspaces import WorkspaceInput
from folio.services.artifacts import conversation_history

router = APIRouter(prefix="/api/workspaces/{workspace}")


class MemoryInput(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=4000)
    category: str = Field(default="", max_length=40)


@router.get("/conversations")
def conversations(workspace: str, runtime: RuntimeDep):
    return runtime.store.conversations(workspace)


@router.post("/conversations", status_code=201)
def create_conversation(workspace: str, body: WorkspaceInput, runtime: RuntimeDep):
    return runtime.store.create_conversation(workspace, body.name)


@router.post("/artifacts/{artifact_id}/conversation")
def continue_artifact(workspace: str, artifact_id: str, runtime: RuntimeDep):
    return runtime.store.conversation_for_artifact(workspace, artifact_id)


@router.get("/conversations/{conversation_id}")
def conversation_detail(
    workspace: str,
    conversation_id: str,
    runtime: RuntimeDep,
    limit: int = Query(30, ge=1, le=100),
    before: str | None = None,
):
    history = conversation_history(runtime.store, workspace, conversation_id, limit, before)
    if before is None:
        runtime.titles.schedule(workspace, conversation_id)
    return history


@router.post("/conversations/{conversation_id}/title")
def generate_conversation_title(workspace: str, conversation_id: str, runtime: RuntimeDep):
    return runtime.titles.generate(workspace, conversation_id)


@router.delete("/conversations/{conversation_id}")
def delete_conversation(workspace: str, conversation_id: str, runtime: RuntimeDep):
    runtime.store.delete_conversation(workspace, conversation_id)
    return {"deleted": conversation_id}


@router.get("/memories")
def memories(workspace: str, runtime: RuntimeDep):
    return runtime.store.memories(workspace)


@router.put("/memories")
def remember(workspace: str, body: MemoryInput, runtime: RuntimeDep):
    if not body.label.strip() or not body.value.strip():
        raise ValueError("请填写标题和具体内容")
    return runtime.store.remember(
        workspace, body.label.strip(), body.value.strip(), category=body.category.strip()
    )


@router.delete("/memories/{memory_id}")
def delete_memory(workspace: str, memory_id: str, runtime: RuntimeDep):
    runtime.store.delete_memory(workspace, memory_id)
    return {"deleted": memory_id}
