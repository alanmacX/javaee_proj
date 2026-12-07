"""Observable tool facts and evidence locations, without copying document values or quotes."""

import inspect
import json
from hashlib import sha256


def _mapping(value):
    return value.model_dump() if hasattr(value, "model_dump") else value


def _source_refs(value, task):
    value = _mapping(value)
    if isinstance(value, dict):
        if value.get("document_id") and "quote" in value:
            document = value["document_id"]
            if document == "task_input":
                source_task = value.get("source_task_id") or task
                yield {
                    "kind": "task_input",
                    "id": source_task,
                    "source_task_id": source_task,
                    "address": value.get("address", "request"),
                }
            else:
                yield {"kind": "document", "id": document, "address": value.get("address", "")}
        for child in value.values():
            yield from _source_refs(child, task)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _source_refs(child, task)


def _distinct_refs(refs, limit=40):
    unique = {}
    for ref in refs:
        if ref.get("id"):
            unique[json.dumps(ref, sort_keys=True, ensure_ascii=False)] = ref
    return list(unique.values())[:limit]


def call_metadata(ops, name, fn, args, kwargs):
    arguments = inspect.signature(fn).bind_partial(*args, **kwargs).arguments
    refs = []
    for key, kind in (
        ("template_id", "document"),
        ("document_id", "document"),
        ("base_artifact_id", "artifact"),
    ):
        if identifier := arguments.get(key):
            if key == "document_id" and arguments.get("kind") == "artifact":
                kind = "artifact"
            refs.append({"kind": kind, "id": identifier})
    source = _mapping(arguments.get("source"))
    if isinstance(source, dict) and source.get("document_id"):
        refs.append({"kind": "document", "id": source["document_id"]})
    refs.extend(_source_refs(arguments, ops.task))
    positions = [
        {key: patch.get(key) for key in ("address", "placeholder", "slot_index")}
        for raw in arguments.get("patches") or arguments.get("fields") or []
        if isinstance(patch := _mapping(raw), dict)
    ]
    fingerprint = {
        "name": name,
        "targets": refs[:3],
        "positions": positions,
        "offset": arguments.get("offset"),
        "kind": arguments.get("kind"),
        "batches": [
            {key: _mapping(batch).get(key) for key in ("sheet", "table", "start_row")}
            for batch in arguments.get("batches", ())
        ],
    }
    key = sha256(
        json.dumps(fingerprint, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {"resource_key": key, "refs": _distinct_refs(refs)}


def resolution_receipt(report):
    resolved = [
        {key: entry[key] for key in ("description", "targets", "task_id", "method") if key in entry}
        for entry in report.get("resolved_this_run", [])
    ]
    missing = report.get("missing") or []
    return {
        "missing": missing,
        "missing_count": len(missing),
        "resolved_this_run": resolved,
        "resolved_count": len(resolved),
        "remaining_placeholder_count": report.get("remaining_placeholder_count", 0),
        "notices": report.get("notices") or [],
        **({"written_count": report["written_count"]} if "written_count" in report else {}),
    }


def result_metadata(ops, name, result, call_refs):
    if name == "search_sources":
        return {
            "summary": f"命中 {len(result)} 处" if result else "未找到匹配位置",
            "hit_count": len(result),
            "refs": _distinct_refs(
                (
                    {"kind": "document", "id": hit["document_id"], "address": hit["address"]}
                    for hit in result
                ),
                limit=6,
            ),
        }
    if not isinstance(result, dict):
        metadata = {"refs": call_refs}
        if isinstance(result, list):
            metadata["summary"] = f"已读取 {len(result)} 项"
        return metadata
    report = result.get("report") or {}
    refs = []
    metadata = {}
    if artifact := result.get("artifact_id"):
        refs.append({"kind": "artifact", "id": artifact})
        written = (
            report.get("written_this_run") or report.get("patches") or report.get("fields") or []
        )
        for patch in written:
            refs.append(
                {
                    "kind": "artifact",
                    "id": artifact,
                    **{key: patch[key] for key in ("address", "slot_index") if key in patch},
                }
            )
        refs.extend(_source_refs(written, ops.task))
        receipt = {"artifact_id": artifact, **resolution_receipt(report)}
        metadata["receipt"] = receipt
        count = report.get("written_count", len(written))
        metadata["written_count"] = count
        receipt["written_count"] = count
        if name == "save_extraction":
            receipt.update(
                commit_state="pending_task_commit", saved_records=result.get("saved_records", 0)
            )
        metadata["summary"] = (
            f"已写入 {count} 处，已解决 {receipt['resolved_count']} 项，"
            f"待补 {receipt['missing_count']} 项"
            if name == "fill_template"
            else "提取结果已暂存，随任务成功入账"
            if name == "save_extraction"
            else "已发布生成文件"
        )
        checks = []
        if name in {"fill_template", "generate_table", "save_extraction"}:
            checks.extend([("citations", "引用核验"), ("types", "类型核验")])
        if name in {"fill_template", "generate_table"}:
            checks.append(("readback", "写后回读"))
        metadata["validation"] = [
            {"code": code, "label": label, "status": "passed"} for code, label in checks
        ]
    elif name == "read_document":
        blocks = result["blocks"]
        return {
            "block_count": len(blocks),
            "refs": [{**ref, "address": blocks[0]["address"]} for ref in call_refs]
            if blocks else call_refs,
        }
    metadata["refs"] = [*call_refs, *_distinct_refs(refs)]
    return metadata


def public_error(exc):
    details = getattr(exc, "details", None)
    if not isinstance(details, dict):
        return {
            "code": "invalid_input",
            "path": [],
            "message": "输入或引用未通过校验，请核对参数与原文位置",
        }
    # 'received' may be an entire arbitrary input. Paths, keys and slot markers suffice for repair.
    return {
        key: details[key]
        for key in (
            "code",
            "path",
            "message",
            "received_keys",
            "allowed",
            "slots",
        )
        if key in details
    }
