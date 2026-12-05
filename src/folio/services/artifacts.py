import json
import os
import tempfile
from pathlib import Path

from folio.documents import generate_summary_table
from folio.documents.artifact_read import artifact_blocks
from folio.documents.preview_grid import table_grids
from folio.errors import NotFoundError
from folio.store import Store


def task_detail(store: Store, workspace: str, task_id: str):
    task = store.task(workspace, task_id)
    task["artifacts"] = store.artifacts(workspace, task_id)
    if task["result"] and "artifacts" in task["result"]:
        task["result"]["artifacts"] = [artifact.copy() for artifact in task["artifacts"]]
    for artifact in task["artifacts"]:
        artifact["download_url"] = (
            f"/api/workspaces/{workspace}/artifacts/{artifact['id']}/download"
        )
    return task


def read_artifact(store: Store, workspace: str, artifact_id: str, offset: int, limit: int):
    artifact = store.artifact(workspace, artifact_id)
    if offset < 0:
        raise ValueError("offset 须大于或等于 0")
    limit = max(1, min(100, limit))
    path = Path(artifact["path"])
    report = json.loads(artifact["report"])
    blocks = artifact_blocks(path, report)
    preview = {
        "name": artifact["name"],
        "report": report,
        "total": len(blocks),
        "blocks": blocks[offset : offset + limit],
    }
    grids = table_grids(
        path,
        generated=report.get("kind") == "generated_table",
        written_addresses=(
            patch["address"]
            for patch in report.get("patches") or ()
            if isinstance(patch, dict) and isinstance(patch.get("address"), str)
        ),
    )
    if grids:
        preview["grids"] = grids
    return preview


def export_extractions(store: Store, workspace: str) -> Path:
    records = store.extractions(workspace)
    if not records:
        raise NotFoundError("当前空间暂无已入库的提取数据")
    type_labels = {
        "text": "文本",
        "number": "数值",
        "date": "日期时间",
        "contact": "联系方式",
        "identifier": "编号标识",
        "boolean": "布尔值",
    }
    columns = [
        "分组",
        "字段",
        "内容",
        "类型",
        "来源文件",
        "位置",
        "原文",
    ]
    rows = [
        [
            r["record_group"] or "—",
            r["field_name"],
            r["field_value"],
            type_labels.get(r["data_type"], r["data_type"]),
            r["document_name"],
            r["address"],
            r["quote"],
        ]
        for r in records
    ]
    fd, tmp_name = tempfile.mkstemp(suffix=".xlsx", prefix="folio-extractions-")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        generate_summary_table(
            tmp_path,
            "提取记录汇总",
            columns,
            rows,
            sheet_name="提取记录",
        )
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path
