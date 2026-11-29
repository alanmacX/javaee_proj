import logging
import sqlite3
from contextlib import closing
from time import perf_counter

from langgraph.checkpoint.sqlite import SqliteSaver

from folio.agent import build_agent, prefer_source_mapping
from folio.config import Settings
from folio.services.runtime import Runtime
from folio.store import Store
from folio.tools import DocumentTools

logger = logging.getLogger(__name__)


class ModelNotConfigured(Exception):
    pass


def submit_task(
    runtime: Runtime,
    workspace: str,
    instruction: str,
    template_id: str | None,
    conversation_id: str | None,
    clear_template: bool,
):
    store = runtime.store

    def create_task():
        task = store.create_task(
            workspace, instruction, template_id, conversation_id, clear_template
        )
        logger.info(
            "Task queued workspace=%s task_id=%s conversation_id=%s",
            workspace,
            task["id"],
            task["conversation_id"],
        )
        return task

    with runtime.provider.task_snapshot() as settings:
        if not settings.api_key and runtime.model is None:
            raise ModelNotConfigured(
                "尚未配置 API Key，请在设置中填写，或在 .env 中配置 FOLIO_API_KEY"
            )
        task = runtime.enqueue(
            create_task,
            lambda task, queued_at: run_task(
                store, workspace, task["id"], queued_at, settings, runtime.model
            ),
        )

    if task["conversation_id"]:
        runtime.titles.schedule(workspace, task["conversation_id"], settings)
        task["conversation_title"] = store.conversation(workspace, task["conversation_id"])["title"]
    return task


def _friendly_task_error(exc: Exception) -> str:
    """Map common provider/runtime failures to actionable Chinese hints without leaking secrets."""
    code = getattr(exc, "status_code", None)
    name = type(exc).__name__.lower()
    if code in {401, 403} or "authentication" in name or "permissiondenied" in name:
        return "模型服务认证失败，请在设置中检查 API Key 是否有效"
    if code == 404 or "notfound" in name:
        return "模型名称或接口路径不存在，请在设置中重新获取并选择可用模型"
    if code == 429 or "ratelimit" in name:
        return "模型服务请求过于频繁或额度不足，请稍后再试"
    if "timeout" in name or isinstance(exc, TimeoutError):
        return "模型服务响应超时，请检查网络或简化单次指令后重试"
    if "recursion" in name:
        return "任务执行步骤超出上限，请缩小单次处理范围后重试"
    return "模型请求失败，请检查接口配置或查看终端日志"


def run_task(
    store: Store, workspace: str, task_id: str, queued_at: float, settings: Settings, model
):
    started_at = perf_counter()
    logger.info(
        "Task started workspace=%s task_id=%s queue_ms=%.1f",
        workspace,
        task_id,
        (started_at - queued_at) * 1000,
    )
    try:
        task = store.task(workspace, task_id)
        store.set_task(task_id, "running")
        store.event(task_id, "status", {"status": "running"})
        tools = DocumentTools(store, workspace, task_id)
        prompt = task["request"]
        targets = store.named_fill_targets(workspace, prompt)
        if not targets and not task["template_id"]:
            targets = tools.pending_fill_targets()
        context = tools.task_context(task["template_id"], targets)
        context["confirmed_memories"] = [
            {key: memory[key] for key in ("label", "value", "document_id")}
            for memory in store.memories(workspace)
        ]
        target = targets[0] if len(targets) == 1 else (task["template_id"] if not targets else None)
        if target:
            review = tools.merge_summary(tools.prepare_merge(target))
            if review["sources"]:
                context["merge_review"] = review
        source_mapping_first = (
            len(targets) <= 1
            and (not task["template_id"] or not targets or targets[0] == task["template_id"])
            and prefer_source_mapping(prompt, context)
        )
        word_transfers = []
        if targets and len(targets) <= 10:
            options = [tools.word_transfer_options(target) for target in targets]
            if all(len(group) == 1 for group in options):
                word_transfers = [group[0] for group in options]
        if task["template_id"]:
            context["selected_form_id"] = task["template_id"]
        # The SQLite context manages transactions; closing releases the file handle.
        with (
            closing(
                sqlite3.connect(store.root / "checkpoints.sqlite", check_same_thread=False)
            ) as conn,
            conn,
        ):
            agent = build_agent(
                settings,
                tools,
                SqliteSaver(conn),
                model=model,
                source_mapping_first=source_mapping_first,
                word_transfers=word_transfers,
                task_context=context,
            )
            config = {
                "configurable": {"thread_id": task["conversation_id"] or task_id},
                "recursion_limit": settings.max_steps,
            }
            for namespace, update in agent.stream(
                {"messages": [{"role": "user", "content": prompt}]},
                config,
                stream_mode="updates",
                subgraphs=True,
            ):
                for payload in update.values():
                    if not isinstance(payload, dict):
                        continue
                    for message in payload.get("messages", []):
                        if message.type == "ai":
                            if message.content and not namespace:
                                store.event(task_id, "assistant_message", {"text": message.content})
                            for call in message.tool_calls:
                                if call["name"] == "task":
                                    store.event(task_id, "delegation", call["args"])
            state = agent.get_state(config).values
            elapsed_ms = int((perf_counter() - started_at) * 1000)
            result = {
                "message": state["messages"][-1].content,
                "artifacts": store.artifacts(workspace, task_id),
                "duration_ms": elapsed_ms,
            }
        store.finish_task(task_id, "completed", result=result, duration_ms=elapsed_ms)
    except Exception as exc:
        finished_at = perf_counter()
        logger.exception(
            "Task failed workspace=%s task_id=%s duration_ms=%.1f total_ms=%.1f",
            workspace,
            task_id,
            (finished_at - started_at) * 1000,
            (finished_at - queued_at) * 1000,
        )
        store.finish_task(
            task_id,
            "failed",
            error=_friendly_task_error(exc),
            duration_ms=int((finished_at - started_at) * 1000),
        )
    else:
        finished_at = perf_counter()
        logger.info(
            "Task completed workspace=%s task_id=%s duration_ms=%.1f total_ms=%.1f",
            workspace,
            task_id,
            (finished_at - started_at) * 1000,
            (finished_at - queued_at) * 1000,
        )
