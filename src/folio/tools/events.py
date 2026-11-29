import logging
from time import perf_counter

from folio.errors import NotFoundError
from folio.store import uid

logger = logging.getLogger(__name__)


def record_tool(ops, actor, name, fn, *args, summary="", completed_summary=None, **kwargs):
    started_at = perf_counter()
    context = (ops.workspace, ops.task, actor, name)
    logger.info("Tool started workspace=%s task_id=%s actor=%s tool=%s", *context)
    call = {"name": name, "actor": actor, "call_id": uid()}
    ops.store.event(
        ops.task,
        "tool_start",
        {**call, "summary": summary} if summary else call,
    )
    try:
        result = fn(*args, **kwargs)
    except (ValueError, NotFoundError) as exc:
        result = {"error": str(exc)}
        ops.store.event(ops.task, "tool_error", {**call, **result})
        logger.warning("Tool rejected workspace=%s task_id=%s actor=%s tool=%s", *context)
        return result
    except Exception:
        ops.store.event(ops.task, "tool_error", {**call, "error": "工具执行失败"})
        raise
    if completed_summary:
        call["summary"] = completed_summary(result)
    ops.store.event(ops.task, "tool_end", call)
    logger.info(
        "Tool completed workspace=%s task_id=%s actor=%s tool=%s duration_ms=%.1f",
        *context,
        (perf_counter() - started_at) * 1000,
    )
    return result
