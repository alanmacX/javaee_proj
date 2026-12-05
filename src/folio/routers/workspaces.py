from fastapi import APIRouter
from pydantic import BaseModel, Field

from folio.campus_seed import seed_campus_workspace
from folio.routers.dependencies import RuntimeDep
from folio.services.search import search_workspace

router = APIRouter()


class WorkspaceInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)


@router.get("/health")
def health(runtime: RuntimeDep):
    settings = runtime.provider.public_settings()
    return {
        "status": "ok",
        "harness": "deepagents",
        "model": settings["model"],
        "model_configured": settings["configured"],
    }


@router.post("/api/workspaces", status_code=201)
def create_workspace(body: WorkspaceInput, runtime: RuntimeDep):
    return runtime.store.create_workspace(body.name)


@router.get("/api/workspaces")
def workspaces(runtime: RuntimeDep):
    return runtime.store.workspaces()


@router.get("/api/workspaces/{workspace}/search")
def search(workspace: str, runtime: RuntimeDep, q: str = "", limit: int = 10):
    return search_workspace(runtime.store, workspace, q, limit)


@router.post("/api/workspaces/{workspace}/seed", status_code=201)
def seed_workspace(workspace: str, runtime: RuntimeDep):
    runtime.store.workspace(workspace)
    return seed_campus_workspace(runtime.store, workspace)


@router.get("/api/workspaces/{workspace}/migration-review")
def migration_review(workspace: str, runtime: RuntimeDep):
    return runtime.store.migration_review(workspace)
