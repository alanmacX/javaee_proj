from fastapi import APIRouter
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from folio.routers.dependencies import RuntimeDep
from folio.services.artifacts import export_extractions as write_extraction_export

router = APIRouter(prefix="/api/workspaces/{workspace}/extractions")


@router.get("")
def list_extractions(workspace: str, runtime: RuntimeDep):
    return runtime.store.extractions(workspace)


@router.delete("/{extraction_id}")
def delete_extraction(workspace: str, extraction_id: str, runtime: RuntimeDep):
    runtime.store.delete_extraction(workspace, extraction_id)
    return {"deleted": extraction_id}


@router.get("/export")
def export_extractions(workspace: str, runtime: RuntimeDep):
    path = write_extraction_export(runtime.store, workspace)
    return FileResponse(
        path,
        filename="提取记录.xlsx",
        background=BackgroundTask(path.unlink, missing_ok=True),
    )
