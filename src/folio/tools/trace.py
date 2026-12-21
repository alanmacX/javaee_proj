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
    # A corrected citation must not change which write attempt the UI links.
    targets = (
        [arguments.get("template_id"), arguments.get("base_artifact_id")]
        if name == "fill_template" else refs[:3]
    )
    fingerprint = {
        "name": name,
        "targets": targets,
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
    remaining_items = [
        {
            "address": item["address"],
            "placeholder": item["placeholder"],
            **({"slot_index": item["slot_index"]} if item.get("slot_index") is not None else {}),
        }
        for item in (report.get("remaining_placeholders") or [])[:8]
    ]
    return {
        "missing": missing,
        "missing_count": len(missing),
        "resolved_this_run": resolved,
        "resolved_count": len(resolved),
        "remaining_placeholder_count": report.get("remaining_placeholder_count", 0),
        **({"remaining_placeholders": remaining_items} if remaining_items else {}),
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


# Existing writer exceptions can include private paths, values or formula text. Match
# recognized failure classes without forwarding their interpolated exception strings.
_WRITE_FAILURES = (
    (("填写依据须", "仅可引用", "指令引用须", "只有指令引用"),
     "source_not_allowed", "这条依据不能用于写入；请选择同一工作区的来源资料或本轮指令"),
    (("引用地址不存在",), "citation_address_not_found",
     "引用地址不存在；用 read_document 或 search_sources 返回的完整 address"),
    (("引用原文不匹配",), "citation_quote_mismatch",
     "该地址找不到引用原文；重新读取后复制该处逐字引用"),
    (("数值与引用原文不匹配", "日期与引用原文不匹配", "数值引用存在歧义"),
     "evidence_value_mismatch", "数值或日期不能由引用核实；精确绑定来源，无法核实则留待补"),
    (("续填须", "已在本任务中", "该基础产物在本任务中已有更新"),
     "stale_or_wrong_base", "请使用同一张表最近一次成功返回的 artifact_id 作为续填底稿"),
    (("位置属于受保护", "位置包含公式", "位置包含 Word 公式", "位置属于公式范围"),
     "protected_target", "目标是表头、公式或合并区域，不能写入；保留原处并核对可写位置"),
    (("不存在的位置", "不存在或不可写", "超出 Excel 行列范围", "工作表不存在"),
     "target_not_writable", "地址无效或不可写；重新读取该表的结构并使用返回的可写位置"),
    (("位置包含原有内容", "位置与原待填表格", "slot_index 超出", "无法确认原有填写值"),
     "write_slot_conflict", "空位不匹配或有原内容；按原表结构核对 placeholder 与 slot_index"),
    (("追加行须", "填写行必须", "列名不存在", "表头行与", "Word 行批次须"),
     "invalid_row_batch", "行批次与表结构不符；使用真实表头及工具返回的下一可写行"),
    (("指定的 replace_text",),
     "replace_text_not_found",
     "指定的 replace_text 在该位置不存在或不唯一；核对原文逐字子串或改用 edit_document"),
    (("禁止覆盖已有产物",),
     "already_filled_slot", "该位置已在底稿中填写过；跳过已填位置，仅提交未填字段"),
    (("重复写入位置",),
     "duplicate_write_target", "同一位置被重复写入；合并为单条 patch 后重试"),
)


def _match_write_failure(raw: str) -> tuple[str, str]:
    for prefixes, code, guidance in _WRITE_FAILURES:
        if raw.startswith(prefixes):
            return code, guidance
    return "invalid_input", "输入或引用未通过校验，请核对参数与原文位置"


def error_code_for_message(raw: str) -> str:
    return _match_write_failure(raw)[0]


def public_error(exc):
    details = getattr(exc, "details", None)
    if not isinstance(details, dict):
        code, guidance = _match_write_failure(str(exc))
        return {"code": code, "path": [], "message": guidance}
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
