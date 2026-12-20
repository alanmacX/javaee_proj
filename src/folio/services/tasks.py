import logging
import sqlite3
from contextlib import ExitStack, closing
from time import perf_counter

from langgraph.checkpoint.serde.types import ERROR
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from folio.agent import build_agent
from folio.config import Settings, ThinkingMode
from folio.errors import ConversationBusy, NotFoundError
from folio.services.documents import annotation_visual_blocks
from folio.services.runtime import Runtime, TaskCancellation, TaskCancelled
from folio.services.task_completion import (
    PREPARE_RETRY_SECONDS,
    StorageRetryTimeout,
    complete_task,
    retry_busy,
)
from folio.services.trace import model_reasoning_text, provider_public_summary
from folio.storage.checkpoints import begin_turn
from folio.storage.tasks import task_request_fingerprint
from folio.store import Store
from folio.tools import DocumentTools

logger = logging.getLogger(__name__)


def _message_usage(message) -> dict[str, int] | None:
    meta = getattr(message, "usage_metadata", None)
    if isinstance(meta, dict) and (meta.get("input_tokens") or meta.get("output_tokens")):
        inp = int(meta.get("input_tokens") or 0)
        out = int(meta.get("output_tokens") or 0)
        tot = int(meta.get("total_tokens") or (inp + out))
        return {"input_tokens": inp, "output_tokens": out, "total_tokens": tot}
    resp_meta = getattr(message, "response_metadata", None) or {}
    tu = resp_meta.get("token_usage")
    if isinstance(tu, dict) and (tu.get("prompt_tokens") or tu.get("completion_tokens")):
        inp = int(tu.get("prompt_tokens") or 0)
        out = int(tu.get("completion_tokens") or 0)
        tot = int(tu.get("total_tokens") or (inp + out))
        return {"input_tokens": inp, "output_tokens": out, "total_tokens": tot}
    return None


class ModelNotConfigured(Exception):
    pass


class _TaskCheckpointer(SqliteSaver):
    def put_writes(self, config, writes, task_id, task_path=""):
        # LangGraph normally serializes exceptions with repr(), including provider payloads.
        writes = [
            (channel, type(value).__name__ if channel == ERROR else value)
            for channel, value in writes
        ]
        super().put_writes(config, writes, task_id, task_path)


def submit_task(
    runtime: Runtime,
    workspace: str,
    instruction: str,
    template_id: str | None,
    conversation_id: str | None,
    clear_template: bool,
    *,
    base_artifact_id: str | None = None,
    allow_memory: bool = False,
    thinking_mode: ThinkingMode | None = None,
    operation_id: str | None = None,
    supplementary_document_ids: list[str] | None = None,
    annotation_ids: list[str] | None = None,
):
    store = runtime.store
    cancellation = TaskCancellation()

    def create_task():
        task = store.create_task(
            workspace, instruction, template_id, conversation_id, clear_template,
            base_artifact_id=base_artifact_id, allow_memory=allow_memory,
            operation_id=operation_id, supplementary_document_ids=supplementary_document_ids,
            annotation_ids=annotation_ids,
            thinking_mode=thinking_mode, effective_thinking_mode=settings.thinking_mode,
        )
        logger.info(
            "Task queued workspace=%s task_id=%s conversation_id=%s",
            workspace,
            task["id"],
            task["conversation_id"],
        )
        return task

    with runtime.provider.task_snapshot() as settings:
        fingerprint = task_request_fingerprint(
            instruction, template_id, conversation_id, clear_template, base_artifact_id,
            allow_memory, supplementary_document_ids, thinking_mode, annotation_ids,
        )
        if existing := store.replayed_task(workspace, operation_id, fingerprint):
            return existing
        if not settings.api_key and runtime.model is None:
            raise ModelNotConfigured(
                "尚未配置 API Key，请在设置中填写，或在 .env 中配置 FOLIO_API_KEY"
            )
        if thinking_mode is not None:
            settings = settings.model_copy(update={"thinking_mode": thinking_mode})
        task = runtime.enqueue(
            create_task,
            lambda task, queued_at: run_task(
                store, workspace, task["id"], queued_at, settings, runtime.model, cancellation
            ),
            cancellation=cancellation,
        )

    if task["conversation_id"]:
        runtime.titles.schedule(workspace, task["conversation_id"], settings)
        task["conversation_title"] = store.conversation(workspace, task["conversation_id"])["title"]
    return task


def _resume_confirmation(runtime, workspace, task_id, decide_fn):
    store = runtime.store
    task = store.task(workspace, task_id)
    cancellation = TaskCancellation()

    def approve():
        job = runtime._task_jobs.get((workspace, task_id))
        if job and not job[1].done():
            raise ConversationBusy("正在保存任务进度，请稍后确认")
        return decide_fn()

    with runtime.provider.task_snapshot() as settings:
        if task["thinking_mode"] is not None:
            settings = settings.model_copy(update={"thinking_mode": task["thinking_mode"]})
        return runtime.enqueue(
            approve,
            lambda _task, queued_at: run_task(
                store, workspace, task_id, queued_at, settings, runtime.model, cancellation,
                resume=True,
            ),
            cancellation=cancellation,
        )


def resume_file_write(runtime, workspace, task_id, request_id, approved):
    return _resume_confirmation(
        runtime,
        workspace,
        task_id,
        lambda: runtime.store.decide_files(workspace, task_id, request_id, approved),
    )


def resume_session_link(runtime, workspace, task_id, request_id, approved):
    return _resume_confirmation(
        runtime,
        workspace,
        task_id,
        lambda: runtime.store.decide_sessions(workspace, task_id, request_id, approved),
    )


class EmptyModelReply(RuntimeError):
    pass


def _friendly_task_error(exc: Exception) -> str:
    """Map common provider/runtime failures to actionable Chinese hints without leaking secrets."""
    if isinstance(exc, EmptyModelReply):
        if exc.args == ("length",):
            return "模型达到输出长度上限，未返回最终回复。请缩小单次处理范围后重试。"
        return "模型未返回最终回复，请重试。"
    code = getattr(exc, "status_code", None)
    name = type(exc).__name__.lower()
    if isinstance(exc, (sqlite3.Error, StorageRetryTimeout)):
        return "本地存储暂时无法完成任务，请稍后重试；模型接口配置无需更改"
    if code in {401, 403} or "authentication" in name or "permissiondenied" in name:
        return "模型服务认证失败，请在设置中检查 API Key 是否有效"
    if code == 402:
        return "模型服务账户余额不足（HTTP 402），请充值或更换有余额的 API Key 后重试"
    if code == 404 or "notfound" in name:
        return "模型名称或接口路径不存在，请在设置中重新获取并选择可用模型"
    if code == 429 or "ratelimit" in name:
        return "模型服务请求过于频繁或额度不足，请稍后再试"
    if "timeout" in name or isinstance(exc, TimeoutError):
        return "模型服务响应超时，请检查网络或简化单次指令后重试"
    if "recursion" in name:
        return "任务执行步骤超出上限，请缩小单次处理范围后重试"
    return "模型请求失败，请检查接口配置或查看终端日志"


def _execute_task(store, task, settings, model, cancellation, connection, *, resume=False):
    cancellation.check()
    workspace, task_id = task["workspace"], task["id"]
    tools = DocumentTools(store, workspace, task_id, suggest_memories=True)
    context = tools.task_context(
        task["template_id"],
        task["conversation_id"],
        supplementary_document_ids=task.get("supplementary_document_ids"),
    )
    if task.get("base_artifact_id"):
        context["selected_base_artifact_id"] = task["base_artifact_id"]
    context["supplementary_document_ids"] = task.get("supplementary_document_ids") or []
    context["confirmed_memories"] = [
        {
            "label": memory["label"],
            "value": memory["value"],
            "category": memory["category"],
            "document_id": memory["document_id"],
            "address": "line:0/offset:0",
            "quote": f"{memory['label']}：{memory['value']}",
        }
        for memory in store.memories(workspace)
    ]
    checkpointer = _TaskCheckpointer(connection)
    agent = build_agent(
        settings,
        tools,
        checkpointer,
        model=model,
        task_context=context,
        check_cancelled=cancellation.check,
    )
    config = {
        "configurable": {"thread_id": task["conversation_id"] or task_id},
        "recursion_limit": settings.max_steps,
    }
    cancellation.check()
    ann_ids = task.get("annotation_ids") or []
    target_ids: list[str] = []
    if task.get("base_artifact_id"):
        target_ids.append(task["base_artifact_id"])
    target_ids.extend(
        item["id"] for item in context.get("recent_outputs") or [] if item.get("id")
    )
    if task.get("template_id"):
        target_ids.append(task["template_id"])
    workspace_anns = store.annotations_for_targets(workspace, target_ids, limit=20)
    if workspace_anns:
        context["workspace_annotations"] = [
            {
                key: item[key]
                for key in (
                    "id",
                    "target_kind",
                    "target_id",
                    "page",
                    "address",
                    "content",
                    "status",
                    "bbox",
                )
                if key in item
            }
            for item in workspace_anns
        ]
    effective_ann_ids = list(ann_ids)
    if not resume and not effective_ann_ids and workspace_anns:
        auto_anns = [a for a in workspace_anns if a.get("status") == "open"][:6]
        if not auto_anns and any(
            kw in task["request"].lower()
            for kw in ("批注", "标注", "评论", "comment", "annotation")
        ):
            auto_anns = workspace_anns[:6]
        if auto_anns:
            effective_ann_ids = [a["id"] for a in auto_anns]
    user_content: str | list[dict] = task["request"]
    fallback_text = ""
    has_images = False
    if not resume and effective_ann_ids:
        visual_blocks, fallback_text = annotation_visual_blocks(
            store, workspace, effective_ann_ids
        )
        has_images = any(block.get("type") == "image_url" for block in visual_blocks)
        if visual_blocks:
            user_content = [{"type": "text", "text": task["request"]}, *visual_blocks]

    def _run_stream(content_payload):
        entry = Command(resume=True) if resume else {
            "messages": [{"role": "user", "content": content_payload}]
        }
        reasoning_buf: list[str] = []
        reasoning_streamed = 0
        last_flush = perf_counter()
        streamed_this_step = False

        def _flush_reasoning(*, force: bool = False) -> None:
            nonlocal last_flush, reasoning_streamed
            if not reasoning_buf:
                return
            pending_len = sum(len(part) for part in reasoning_buf)
            if not force and pending_len < 40 and perf_counter() - last_flush < 0.25:
                return
            chunk = "".join(reasoning_buf)
            reasoning_buf.clear()
            last_flush = perf_counter()
            if settings.api_key:
                chunk = chunk.replace(settings.api_key, "[密钥已隐藏]")
            remaining = 12_000 - reasoning_streamed
            if remaining <= 0 or not chunk:
                return
            if len(chunk) > remaining:
                chunk = chunk[:remaining]
            reasoning_streamed += len(chunk)
            store.event(workspace, task_id, "reasoning_delta", {"text": chunk})

        with closing(
            agent.stream(
                entry,
                config,
                stream_mode=["updates", "messages"],
                subgraphs=True,
            )
        ) as updates:
            for namespace, mode, data in updates:
                cancellation.check()
                if mode == "messages":
                    if not isinstance(data, tuple) or len(data) != 2:
                        continue
                    chunk_msg, _meta = data
                    if not namespace and getattr(chunk_msg, "type", "") in {
                        "AIMessageChunk",
                        "ai",
                    }:
                        delta = (
                            getattr(chunk_msg, "additional_kwargs", None) or {}
                        ).get("reasoning_content")
                        if isinstance(delta, str) and delta:
                            reasoning_buf.append(delta)
                            streamed_this_step = True
                            _flush_reasoning()
                    continue
                if mode != "updates" or not isinstance(data, dict):
                    continue
                _flush_reasoning(force=True)
                for payload in data.values():
                    if not isinstance(payload, dict):
                        continue
                    for message in payload.get("messages", []):
                        if message.type == "ai":
                            if usage := _message_usage(message):
                                store.event(workspace, task_id, "usage", usage)
                            if not namespace:
                                if streamed_this_step:
                                    store.event(
                                        workspace,
                                        task_id,
                                        "reasoning_delta",
                                        {"text": "", "done": True},
                                    )
                                    streamed_this_step = False
                                    reasoning_streamed = 0
                                elif reasoning := model_reasoning_text(message, settings):
                                    store.event(
                                        workspace, task_id, "reasoning", {"text": reasoning}
                                    )
                            if not namespace and (
                                summary := provider_public_summary(message, settings)
                            ):
                                store.event(
                                    workspace, task_id, "model_summary", {"public_summary": summary}
                                )
                            if not namespace and (text := message.text.strip()):
                                store.event(workspace, task_id, "assistant_message", {"text": text})
                            for call in message.tool_calls:
                                if call["name"] == "task":
                                    store.event(workspace, task_id, "delegation", {
                                        "subagent_type": call["args"].get("subagent_type", ""),
                                        "summary": "委派核对资料或待填表格",
                                    })
        _flush_reasoning(force=True)

    try:
        _run_stream(user_content)
    except Exception as exc:
        msg = str(exc).lower()
        code = getattr(exc, "status_code", None)
        if (
            not resume
            and has_images
            and code in (400, 422)
            and any(k in msg for k in ("image", "vision", "multimodal", "content"))
        ):
            logger.warning(
                "当前模型不支持多模态图片，回退为批注坐标文本继续执行 workspace=%s task_id=%s",
                workspace,
                task_id,
            )
            text_only = (
                f"{task['request']}\n\n{fallback_text}"
                if fallback_text
                else task["request"]
            )
            _run_stream(text_only)
        else:
            raise
    cancellation.check()
    snapshot = agent.get_state(config)
    if snapshot.interrupts:
        payload = snapshot.interrupts[0].value
        if isinstance(payload, dict) and payload.get("kind") == "session_confirmation":
            store.event(
                workspace, task_id, "session_confirmation", {"sessions": payload["sessions"]}
            )
        else:
            store.event(workspace, task_id, "file_confirmation", payload)
        return None
    final = snapshot.values["messages"][-1]
    if final.type == "ai" and (text := final.text.strip()):
        usage_events = [
            e["payload"] for e in store.events(workspace, task_id) if e.get("kind") == "usage"
        ]
        summary_usage = {
            "input_tokens": sum(int(u.get("input_tokens") or 0) for u in usage_events),
            "output_tokens": sum(int(u.get("output_tokens") or 0) for u in usage_events),
            "total_tokens": sum(int(u.get("total_tokens") or 0) for u in usage_events),
            "llm_calls": len(usage_events),
        }
        return {"message": text, "usage": summary_usage}

    finish_reason = final.response_metadata.get("finish_reason")
    if finish_reason == "length":
        raise EmptyModelReply("length")
    raise EmptyModelReply("empty")


def run_task(
    store: Store,
    workspace: str,
    task_id: str,
    queued_at: float,
    settings: Settings,
    model,
    cancellation: TaskCancellation,
    *,
    resume: bool = False,
):
    started_at = perf_counter()
    result = failure = None
    paused = False
    with ExitStack() as resources:
        try:
            with cancellation.lock:
                if cancellation.phase != "queued" or cancellation.requested.is_set():
                    return
                cancellation.phase = "preparing"
            task = store.task(workspace, task_id)
            if task["status"] != ("running" if resume else "queued"):
                return
            cancellation.check()
            connection = resources.enter_context(closing(sqlite3.connect(
                store.root / "checkpoints.sqlite", timeout=1, check_same_thread=False
            )))
            # No cancellation mutex is held while waiting for local storage.
            if not resume:
                retry_busy(
                    lambda: begin_turn(
                        connection, store, workspace, task_id, task["conversation_id"] or task_id
                    ),
                    workspace, task_id, timeout=PREPARE_RETRY_SECONDS, check=cancellation.check,
                )
            with cancellation.lock:
                cancellation.check()
                cancellation.phase = "running"
            if not resume and not store.start_task(workspace, task_id):
                raise TaskCancelled()
            # Raise checkpoint busy_timeout after cancellable prepare so long-running
            # LangGraph checkpoint writes do not fail on 1s lock contention.
            connection.execute("PRAGMA busy_timeout=1500")
            logger.info(
                "Task started workspace=%s task_id=%s queue_ms=%.1f",
                workspace,
                task_id,
                (started_at - queued_at) * 1000,
            )
            task = store.task(workspace, task_id)
            result = _execute_task(
                store,
                task,
                settings,
                model,
                cancellation,
                connection,
                **({"resume": True} if resume else {}),
            )
            paused = result is None
        except Exception as exc:
            failure = exc

        try:
            resources.close()
        except Exception as exc:
            logger.error(
                "Task cleanup failed workspace=%s task_id=%s error_type=%s",
                workspace, task_id, type(exc).__name__,
            )
            failure = exc

        with cancellation.lock:
            if paused and failure is None and not cancellation.requested.is_set():
                cancellation.phase = "paused"
                return
            finished_at = perf_counter()
            cancellation.completing = True
            elapsed_ms = int((finished_at - started_at) * 1000)
            if cancellation.requested.is_set():
                status, result, error = "cancelled", None, None
            elif failure is not None:
                status, result, error = "failed", None, _friendly_task_error(failure)
            else:
                status, error = "completed", None
                result["duration_ms"] = elapsed_ms
        complete_task(
            store, workspace, task_id, status=status,
            result=result, error=error, duration_ms=elapsed_ms,
        )
        if status == "completed" and task.get("annotation_ids"):
            for ann_id in task["annotation_ids"]:
                try:
                    store.update_annotation(workspace, ann_id, status="resolved")
                except NotFoundError:
                    pass
        try:
            finished = store.task(workspace, task_id)
            status = finished["status"]
            wall_ms = finished["duration_ms"] or elapsed_ms
        except NotFoundError:
            status = "deleted"
            wall_ms = elapsed_ms

    if isinstance(failure, EmptyModelReply):
        logger.warning(
            "Model reply was empty workspace=%s task_id=%s reason=%s",
            workspace, task_id, failure.args[0],
        )
    logger.log(
        logging.ERROR if status in {"failed", "recovery_failed"} else logging.INFO,
        "Task %s workspace=%s task_id=%s duration_ms=%d last_segment_ms=%.1f "
        "error_type=%s error_status=%s",
        status,
        workspace,
        task_id,
        wall_ms,
        (finished_at - started_at) * 1000,
        type(failure).__name__ if failure is not None else None,
        getattr(failure, "status_code", None),
    )
