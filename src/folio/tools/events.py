import logging
from time import perf_counter

from langchain_core.tools import ToolException

from folio.errors import NotFoundError
from folio.store import uid
from folio.tools.trace import call_metadata, public_error, result_metadata

logger = logging.getLogger(__name__)


def record_tool(ops, actor, name, fn, *args, summary="", completed_summary=None, **kwargs):
    started_at = perf_counter()
    context = (ops.workspace, ops.task, actor, name)
    logger.info("Tool started workspace=%s task_id=%s actor=%s tool=%s", *context)
    call = {
        "name": name,
        "actor": actor,
        "call_id": uid(),
        **call_metadata(ops, name, fn, args, kwargs),
    }
    previous = ops.store.previous_tool_attempt(
        ops.workspace, ops.task, actor, name, call["resource_key"]
    )
    if previous is not None:
        call.update(retry_of=previous["call_id"], attempt=previous.get("attempt", 1) + 1)
    else:
        call["attempt"] = 1
    ops.store.event(
        ops.workspace,
        ops.task,
        "tool_start",
        {**call, "status": "running", **({"summary": f"计划：{summary}"} if summary else {})},
    )
    try:
        result = fn(*args, **kwargs)
    except (ValueError, NotFoundError) as exc:
        info = public_error(exc)
        result = {
            "error": str(exc),
            "error_info": info,
            "call_id": call["call_id"],
        }
        ops.store.event(
            ops.workspace,
            ops.task,
            "tool_error",
            {
                **call,
                "status": "error",
                "error": info["message"],
                "error_info": info,
                "duration_ms": int((perf_counter() - started_at) * 1000),
            },
        )
        logger.warning(
            "Tool rejected workspace=%s task_id=%s actor=%s tool=%s reason=%s",
            *context, info["code"],
        )
        # LangChain preserves this dict for direct calls and emits an error ToolMessage for agents.
        raise ToolException(result) from None
    except Exception:
        ops.store.event(
            ops.workspace,
            ops.task,
            "tool_error",
            {
                **call,
                "status": "error",
                "error": "工具执行失败",
                "duration_ms": int((perf_counter() - started_at) * 1000),
            },
        )
        raise
    if completed_summary:
        call["summary"] = completed_summary(result)
    metadata = result_metadata(ops, name, result, call["refs"])
    ops.store.event(
        ops.workspace,
        ops.task,
        "tool_end",
        {
            **call,
            **metadata,
            "status": "success",
            "duration_ms": int((perf_counter() - started_at) * 1000),
        },
    )
    logger.info(
        "Tool completed workspace=%s task_id=%s actor=%s tool=%s duration_ms=%.1f",
        *context,
        (perf_counter() - started_at) * 1000,
    )
    return result


def validation_error(ops, actor, name, error):
    issues = [
        {"code": item["type"], "path": list(item["loc"]), "message": item["msg"]}
        for item in error.errors(include_input=False, include_context=False, include_url=False)
    ]
    info = {
        "code": "schema_validation",
        "path": issues[0]["path"] if issues else [],
        "message": "工具参数不符合要求，请按字段路径修正",
        "issues": issues,
    }
    call = {"name": name, "actor": actor, "call_id": uid()}
    ops.store.event(
        ops.workspace,
        ops.task,
        "tool_error",
        {**call, "status": "error", "error_info": info, "error": info["message"], "duration_ms": 0},
    )
    logger.warning(
        "Tool schema rejected workspace=%s task_id=%s actor=%s tool=%s",
        ops.workspace,
        ops.task,
        actor,
        name,
    )
    return {"error": info["message"], "error_info": info, "call_id": call["call_id"]}
