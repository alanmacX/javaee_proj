import json
import os
import re
import tempfile
from pathlib import Path
from shutil import copyfile

from folio.documents import TEMPLATE_FORMATS, generate_summary_table
from folio.documents.artifact_read import artifact_blocks
from folio.documents.delivery import DELIVERY_FORMATS, inspect_delivery
from folio.documents.docx_write import docx_editable_cells, write_docx
from folio.documents.metadata import typed_value
from folio.documents.missing import reconcile_missing, report_missing_state, report_missing_targets
from folio.documents.preview_grid import table_grids
from folio.documents.xlsx_write import write_xlsx, xlsx_editable_cells
from folio.errors import ArtifactSuperseded, NotFoundError
from folio.services.delivery import ensure_delivery_summaries, inspect_artifact
from folio.services.memory_candidates import extract_memory_candidates
from folio.store import Store, uid

_INVALID_CELL_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _download_url(workspace, artifact_id):
    return f"/api/workspaces/{workspace}/artifacts/{artifact_id}/download"


def _version_list(store, workspace, task, artifact_id):
    versions = store.artifact_versions(workspace, task, artifact_id)
    return _enrich_versions(workspace, versions)


def _enrich_versions(workspace, versions):
    by_id = {entry["id"]: entry for entry in versions}
    parent_ids = {entry["parent_id"] for entry in versions if entry.get("parent_id")}
    enriched = []
    for number, entry in enumerate(versions, 1):
        parent = by_id.get(entry.get("parent_id"))
        delta_filled = (
            entry["filled_count"] - parent["filled_count"]
            if parent is not None
            else entry["filled_count"]
        )
        enriched.append({
            **entry,
            "download_url": _download_url(workspace, entry["id"]),
            "version": number,
            "is_leaf": entry["id"] not in parent_ids,
            "delta_filled": delta_filled,
        })
    return enriched


def _original_template(store, workspace, report, path):
    if original_id := report.get("template_id") or report.get("document_id"):
        try:
            original = Path(store.document(workspace, original_id, with_blocks=False)["path"])
        except NotFoundError:
            return None
        if original.suffix.lower() == path.suffix.lower() and original.is_file():
            return original
    return None


def _patches(report):
    previous = {}
    for patch in report.get("patches") or ():
        if isinstance(patch, dict) and isinstance(patch.get("address"), str) and "value" in patch:
            address = patch["address"]
            if address in previous:
                entries = previous[address].get("slots", [previous[address]])
                previous[address] = {"slots": [*entries, patch]}
            else:
                previous[address] = patch
    return previous


def _missing_cells(path, grids, report):
    targets = report_missing_targets(path, report, grids=grids)
    return {
        item: addresses[0]["address"] for item, addresses in targets.items() if len(addresses) == 1
    }


def _grid_cells(grids):
    return {
        cell["address"]: cell
        for grid in grids
        for row in grid["rows"]
        for cell in row["cells"]
        if cell["address"] is not None
    }


def _preview_edits(store, workspace, path, report, grids, previous, generated):
    cells = _grid_cells(grids)
    missing = _missing_cells(path, grids, report)
    original = (
        None if report.get("exemplar_mode") else _original_template(store, workspace, report, path)
    )
    editable_cells = xlsx_editable_cells if path.suffix.lower() == ".xlsx" else docx_editable_cells
    candidates = cells.keys() | missing.values()
    editable = editable_cells(path, original, previous, generated, candidates)
    if extra := (set(missing.values()) & editable.keys()) - cells.keys():
        grids = table_grids(path, generated=generated, written_addresses=previous.keys() | extra)
        cells = _grid_cells(grids)
        if additional := cells.keys() - candidates:
            editable.update(editable_cells(path, original, previous, generated, additional))
    for address, metadata in editable.items():
        if address in cells:
            cells[address].update(metadata)
    return grids, missing


def _attach_versions(store, workspace, tasks):
    outputs = [
        (artifact, task["id"]) for task in tasks if task["status"] == "completed"
        for artifact in task["artifacts"]
        if artifact["report"].get("kind") in {"document_edit", "template_fill"}
    ]
    groups = store.artifact_version_groups(workspace, {file["id"]: task for file, task in outputs})
    for artifact, _task in outputs:
        artifact["versions"] = _enrich_versions(workspace, groups[artifact["id"]])


def _attach_wall_durations(store, workspace, tasks):
    finished = [task["id"] for task in tasks if task["status"] not in {"queued", "running"}]
    resumed = store.resumed_task_durations(workspace, finished)
    for task in tasks:
        if (wall := resumed.get(task["id"], 0)) > (task.get("duration_ms") or 0):
            task["duration_ms"] = wall
            if "duration_ms" in (task.get("result") or {}):
                task["result"]["duration_ms"] = wall


def _interactions(store, workspace, task):
    if task["status"] == "running":
        task["file_confirmation"] = store.pending_files(workspace, task["id"])
        task["session_confirmation"] = store.pending_sessions(workspace, task["id"])
    if task["status"] == "completed":
        task["memory_suggestions"] = store.memory_suggestions(workspace, task["id"])


def task_detail(store: Store, workspace: str, task_id: str):
    task = store.task(workspace, task_id)
    _interactions(store, workspace, task)
    _attach_wall_durations(store, workspace, [task])
    ensure_delivery_summaries(store, workspace, [task_id])
    task["artifacts"] = store.artifacts(workspace, task_id)
    _attach_versions(store, workspace, [task])
    for artifact in task["artifacts"]:
        artifact["download_url"] = _download_url(workspace, artifact["id"])
    if task["result"] is not None:
        task["result"]["artifacts"] = [
            {key: artifact[key] for key in ("id", "name", "download_url")}
            for artifact in task["artifacts"]
        ]
    return task


def conversation_history(store: Store, workspace: str, conversation: str, limit: int, before):
    session = store.conversation(workspace, conversation)
    tasks, cursor = store.conversation_tasks(workspace, conversation, limit, before)
    ensure_delivery_summaries(store, workspace, [task["id"] for task in tasks])
    by_task = {task["id"]: [] for task in tasks}
    for artifact in store.artifact_summaries(workspace, list(by_task)):
        artifact["download_url"] = _download_url(workspace, artifact["id"])
        by_task[artifact.pop("task")].append(artifact)
    for task in tasks:
        task["artifacts"] = by_task[task["id"]]
        _interactions(store, workspace, task)
    _attach_versions(store, workspace, tasks)
    _attach_wall_durations(store, workspace, tasks)
    return {**session, "tasks": tasks, "next_before": cursor}


def read_artifact(store: Store, workspace: str, artifact_id: str, offset: int, limit: int):
    artifact = store.artifact(workspace, artifact_id)
    if offset < 0:
        raise ValueError("offset 须大于或等于 0")
    limit = max(1, min(100, limit))
    path = Path(artifact["path"])
    report = (
        inspect_artifact(store, workspace, artifact)
        if path.suffix.lower() in DELIVERY_FORMATS else json.loads(artifact["report"])
    )
    blocks = artifact_blocks(path, report)
    preview = {
        "name": artifact["name"],
        "report": report,
        "total": len(blocks),
        "blocks": blocks[offset : offset + limit],
    }
    previous = _patches(report)
    generated = report.get("kind") == "generated_table"
    targets, unlocated = report_missing_state(path, report)
    requested = previous.keys() | {
        p["address"] for p in report.get("remaining_placeholders", [])
    } | {
        target["address"] for addresses in targets.values() for target in addresses
    }
    grids = table_grids(path, generated=generated, written_addresses=requested)
    missing = _missing_cells(path, grids, report)
    preview["missing_targets"] = targets
    preview["missing_unlocated"] = unlocated
    if missing:
        preview["missing_addresses"] = missing
    if grids:
        grids, missing = _preview_edits(store, workspace, path, report, grids, previous, generated)
        preview["grids"] = grids
        if missing:
            preview["missing_addresses"] = missing
    if candidates := extract_memory_candidates(report, grids):
        preview["memory_candidates"] = candidates
    versions = _version_list(store, workspace, artifact["task"], artifact_id)
    if report.get("kind") == "document_edit" or path.suffix.lower() in TEMPLATE_FORMATS:
        preview["versions"] = versions
    return preview


def edit_artifact(store: Store, workspace: str, artifact_id: str, edits, resolved_missing):
    artifact = store.artifact(workspace, artifact_id)
    path = Path(artifact["path"])
    suffix = path.suffix.lower()
    task = artifact["task"]
    if suffix not in TEMPLATE_FORMATS:
        raise ValueError("人工修订仅支持 Excel 和 Word 生成文件")
    if not edits and not resolved_missing:
        raise ValueError("请提供修改位置或已补充的待补项")
    versions = store.artifact_versions(workspace, task, artifact_id)
    if any(item.get("parent_id") == artifact_id for item in versions):
        raise ArtifactSuperseded("该生成文件已有新版本，请在最新版本上修改")
    report = json.loads(artifact["report"])
    missing = report.get("missing") or []
    resolved = set(resolved_missing)
    if resolved - set(missing):
        raise ValueError("待补项已变更，请刷新生成文件后重试")
    for edit in edits:
        if isinstance(edit["value"], str) and _INVALID_CELL_TEXT.search(edit["value"]):
            raise ValueError(f"单元格包含无效字符：{edit['address']}")
    version_id = uid()
    directory = store.root / workspace / "outputs"
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / f"{version_id}{suffix}"
    try:
        if edits:
            previous = _patches(report)
            writer = write_xlsx if suffix == ".xlsx" else write_docx
            written, _ = writer(
                path,
                output,
                edits,
                (),
                original=(
                    None
                    if report.get("exemplar_mode")
                    else _original_template(store, workspace, report, path)
                ),
                revisions=previous,
                generated=report.get("kind") == "generated_table",
            )
            def revision_key(patch):
                index = patch.get("slot_index")
                return (
                    patch["address"], index if index is not None else patch.get("placeholder", "")
                )

            revised = {
                revision_key(patch): {**patch, "source": "人工修订", "sources": []}
                for patch in written
            }
            consumed = set()
            updated = []
            for patch in report.get("patches", []):
                key = revision_key(patch)
                if key not in revised and patch.get("slot_index") is None:
                    matches = [candidate for candidate, value in revised.items()
                               if value["address"] == patch["address"]
                               and value.get("placeholder", "") == patch.get("placeholder", "")]
                    if len(matches) == 1:
                        key = matches[0]
                if key in revised:
                    updated.append(revised[key])
                    consumed.add(key)
                else:
                    updated.append(patch)
            updated.extend(value for key, value in revised.items() if key not in consumed)
            report["patches"] = updated
            if "total_written_cells" in (report.get("validation") or {}):
                report["validation"]["total_written_cells"] = len(
                    previous.keys() | {address for address, _ in revised}
                )
        else:
            copyfile(path, output)
        original = _original_template(store, workspace, report, path)
        report.update(
            reconcile_missing(
                output,
                report,
                original=original,
                prior=report,
                resolved=resolved,
            )
        )
        report.pop("base_artifact_id", None)
        report["parent_artifact_id"] = artifact_id
        report.update(inspect_delivery(output, report, original=original))
        store.save_artifact(workspace, task, version_id, output, report, artifact["name"])
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return {
        "id": version_id,
        "name": artifact["name"],
        "download_url": _download_url(workspace, version_id),
        "report": report,
        "versions": _version_list(store, workspace, task, version_id),
    }


def _export_value(record):
    value = record["field_value"]
    kind = record["data_type"]
    try:
        if kind == "number":
            return typed_value(json.loads(value), kind, record["field_name"])
        if kind == "boolean" and value in {"True", "False"}:
            return value == "True"
        if kind == "date":
            return typed_value(value, kind, record["field_name"])
    except ValueError:
        # Older extraction records may contain free text under a numeric or date label.
        pass
    return value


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
        "来源任务",
        "执行任务",
    ]
    rows = [
        [
            r["record_group"] or "—",
            r["field_name"],
            _export_value(r),
            type_labels.get(r["data_type"], r["data_type"]),
            (
                ("来源指令" if r.get("source_task_id") else "历史指令（轮次未知）")
                if r["document_id"] == "task_input"
                else r["document_name"]
            ),
            r["address"],
            r["quote"],
            r.get("source_task_id") or ("轮次未知" if r["document_id"] == "task_input" else "—"),
            r["task_id"],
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
