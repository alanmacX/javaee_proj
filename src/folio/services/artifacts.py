import json
import os
import re
import tempfile
from pathlib import Path
from shutil import copyfile

from folio.documents import TEMPLATE_FORMATS, generate_summary_table
from folio.documents.artifact_read import artifact_blocks
from folio.documents.docx_write import docx_editable_cells, write_docx
from folio.documents.preview_grid import table_grids
from folio.documents.xlsx_write import write_xlsx, xlsx_editable_cells
from folio.errors import ArtifactSuperseded, NotFoundError
from folio.store import Store, uid

_WORD_CELL = re.compile(
    r"(?<![A-Za-z0-9_:/])table:\d+/row:\d+/cell:\d+"
    r"(?:/subtable:\d+/row:\d+/cell:\d+)*(?![A-Za-z0-9_/])"
)
_SINGLE_SHEET_CELL = re.compile(
    r"(?<![\w$])\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})"
    r"(?![\w]|:\$?[A-Za-z]{1,3}\$?\d)"
)
_INVALID_CELL_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _download_url(workspace, artifact_id):
    return f"/api/workspaces/{workspace}/artifacts/{artifact_id}/download"


def _version_list(store, workspace, task, artifact_id):
    versions = store.artifact_versions(workspace, task, artifact_id)
    return [
        {**entry, "download_url": _download_url(workspace, entry["id"]), "version": number}
        for number, entry in enumerate(versions, 1)
    ]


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
    return {
        patch["address"]: patch
        for patch in report.get("patches") or ()
        if isinstance(patch, dict)
        and isinstance(patch.get("address"), str)
        and "value" in patch
    }


def _missing_cells(path, grids, missing):
    if not missing:
        return {}
    if path.suffix.lower() == ".xlsx":
        sheets = "|".join(re.escape(grid["id"]) for grid in grids)
        reference = re.compile(
            rf"(?<![A-Za-z0-9_!$])(?P<sheet>{sheets})!\$?(?P<col>[A-Za-z]{{1,3}})"
            r"\$?(?P<row>[1-9][0-9]{0,6})(?![A-Za-z0-9_]|:\$?[A-Za-z]{1,3}\$?\d)"
        )
        result = {}
        for item in missing:
            candidates = {
                f"{match['sheet']}!{match['col'].upper()}{match['row']}"
                for match in reference.finditer(item)
            }
            if not candidates and len(grids) == 1 and "!" not in item:
                candidates.update(
                    f"{grids[0]['id']}!{col.upper()}{row}"
                    for col, row in _SINGLE_SHEET_CELL.findall(item)
                )
            if len(candidates) == 1:
                result[item] = candidates.pop()
        return result
    return {
        item: candidates.pop()
        for item in missing
        if len(candidates := set(_WORD_CELL.findall(item))) == 1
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
    missing = _missing_cells(path, grids, report.get("missing") or ())
    original = _original_template(store, workspace, report, path)
    editable_cells = xlsx_editable_cells if path.suffix.lower() == ".xlsx" else docx_editable_cells
    candidates = cells.keys() | missing.values()
    editable = editable_cells(path, original, previous, generated, candidates)
    missing = {item: address for item, address in missing.items() if address in editable}
    if extra := set(missing.values()) - cells.keys():
        grids = table_grids(path, generated=generated, written_addresses=previous.keys() | extra)
        cells = _grid_cells(grids)
        if additional := cells.keys() - candidates:
            editable.update(editable_cells(path, original, previous, generated, additional))
    for address, metadata in editable.items():
        if address in cells:
            cells[address].update(metadata)
    return grids, missing


def task_detail(store: Store, workspace: str, task_id: str):
    task = store.task(workspace, task_id)
    task["artifacts"] = store.artifacts(workspace, task_id)
    if task["result"] and "artifacts" in task["result"]:
        task["result"]["artifacts"] = [artifact.copy() for artifact in task["artifacts"]]
    for artifact in task["artifacts"]:
        artifact["download_url"] = _download_url(workspace, artifact["id"])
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
    previous = _patches(report)
    generated = report.get("kind") == "generated_table"
    grids = table_grids(path, generated=generated, written_addresses=previous)
    if grids:
        grids, missing = _preview_edits(store, workspace, path, report, grids, previous, generated)
        preview["grids"] = grids
        if missing:
            preview["missing_addresses"] = missing
    if path.suffix.lower() in TEMPLATE_FORMATS:
        preview["versions"] = _version_list(store, workspace, artifact["task"], artifact_id)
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
    if store.artifact_versions(workspace, task, artifact_id)[-1]["id"] != artifact_id:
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
                original=_original_template(store, workspace, report, path),
                revisions=previous,
                generated=report.get("kind") == "generated_table",
            )
            for patch in written:
                previous[patch["address"]] = {**patch, "source": "人工修订", "sources": []}
            report["patches"] = list(previous.values())
            if "total_written_cells" in (report.get("validation") or {}):
                report["validation"]["total_written_cells"] = len(previous)
        else:
            copyfile(path, output)
        report["missing"] = [item for item in missing if item not in resolved]
        report.pop("base_artifact_id", None)
        report["parent_artifact_id"] = artifact_id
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
