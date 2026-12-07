import json
from pathlib import Path

from folio.documents.delivery import DELIVERY_FORMATS, inspect_delivery
from folio.errors import NotFoundError


def _original(store, workspace, report, path):
    document_id = report.get("template_id") or report.get("document_id")
    if document_id:
        try:
            original = Path(store.document(workspace, document_id, with_blocks=False)["path"])
        except NotFoundError:
            return None
        if original.suffix.lower() == path.suffix.lower() and original.is_file():
            return original
    return None


def inspect_artifact(store, workspace, artifact):
    path = Path(artifact["path"])
    if not path.is_file():
        raise NotFoundError("生成文件当前不可用")
    report = json.loads(artifact["report"])
    scan = inspect_delivery(path, report, original=_original(store, workspace, report, path))
    return {**report, **scan}


def ensure_delivery_summaries(store, workspace, task_ids):
    for artifact in store.unchecked_delivery_artifacts(workspace, task_ids):
        path = Path(artifact["path"])
        if path.suffix.lower() not in DELIVERY_FORMATS or not path.is_file():
            continue
        report = inspect_artifact(store, workspace, artifact)
        store.update_delivery_metadata(workspace, artifact["id"], report)


def download_check(store, workspace, artifact_id):
    artifact = store.artifact(workspace, artifact_id)
    report = inspect_artifact(store, workspace, artifact)
    return {
        "id": artifact_id, "name": artifact["name"], "report": report,
        "download_url": f"/api/workspaces/{workspace}/artifacts/{artifact_id}/download",
        "placeholders": report["remaining_placeholders"],
        "placeholder_count": report["remaining_placeholder_count"],
        "truncated": report["remaining_placeholders_truncated"],
    }
