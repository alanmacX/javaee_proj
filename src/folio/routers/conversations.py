from fastapi import APIRouter
from pydantic import BaseModel, Field

from folio.routers.dependencies import RuntimeDep
from folio.routers.workspaces import WorkspaceInput
from folio.services.artifacts import task_detail

router = APIRouter(prefix="/api/workspaces/{workspace}")


class MemoryInput(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=4000)


@router.get("/conversations")
def conversations(workspace: str, runtime: RuntimeDep):
    return runtime.store.conversations(workspace)


@router.post("/conversations", status_code=201)
def create_conversation(workspace: str, body: WorkspaceInput, runtime: RuntimeDep):
    return runtime.store.create_conversation(workspace, body.name)


@router.get("/conversations/{conversation_id}")
def conversation_detail(workspace: str, conversation_id: str, runtime: RuntimeDep):
    store = runtime.store
    session = store.conversation(workspace, conversation_id)
    runtime.titles.schedule(workspace, conversation_id)
    return {
        **session,
        "tasks": [
            task_detail(store, workspace, task["id"])
            for task in store.conversation_tasks(workspace, conversation_id)
        ],
    }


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
    return runtime.store.remember(workspace, body.label.strip(), body.value.strip())


@router.delete("/memories/{memory_id}")
def delete_memory(workspace: str, memory_id: str, runtime: RuntimeDep):
    runtime.store.delete_memory(workspace, memory_id)
    return {"deleted": memory_id}
