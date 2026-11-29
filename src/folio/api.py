import json
import logging
import os
import sqlite3
import tempfile
import urllib.error
import urllib.request
from asyncio import sleep
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing
from pathlib import Path
from threading import BoundedSemaphore, Lock
from time import perf_counter
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from folio.agent import build_agent, draft_conversation_title, prefer_source_mapping
from folio.campus_seed import seed_campus_workspace
from folio.config import Settings
from folio.documents import SUPPORTED, classify_document, generate_summary_table, parse
from folio.logging_config import business_logging
from folio.reconciliation import split_notes
from folio.store import ConversationBusy, Store
from folio.tools import DocumentTools

logger = logging.getLogger(__name__)


class WorkspaceInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TaskInput(BaseModel):
    instruction: str = Field(min_length=1, max_length=12000)
    template_id: str | None = None
    conversation_id: str | None = None
    clear_template: bool = False


class MemoryInput(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=4000)


class ProviderInput(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=1000)
    api_key: str = Field(default="", max_length=2000)


class ModelListInput(BaseModel):
    base_url: str = Field(min_length=1, max_length=1000)
    api_key: str = Field(default="", max_length=2000)


class ClassifyInput(BaseModel):
    document_ids: list[str] | None = None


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


def create_app(settings: Settings | None = None, model=None):
    settings = settings or Settings()
    store = Store(settings.data_dir)
    provider_file = store.root / "provider.json"
    if provider_file.exists() and model is None:
        saved = json.loads(provider_file.read_text())
        settings.model = saved["model"]
        settings.base_url = saved["base_url"]
        settings.api_key = saved["api_key"]
    title_jobs = {}
    title_lock = Lock()

    def schedule_title(workspace, conversation_id):
        if not conversation_id or not settings.api_key:
            return None
        key = workspace, conversation_id
        with title_lock:
            if key in title_jobs:
                return title_jobs[key]
            _, first = store.title_request(workspace, conversation_id)
            if not first:
                return None
            job = app.state.title_executor.submit(make_title, workspace, conversation_id)
            title_jobs[key] = job
            return job

    def make_title(workspace, conversation_id):
        session, request = store.title_request(workspace, conversation_id)
        if not request or not (settings.api_key or model):
            return session
        try:
            title = draft_conversation_title(settings, request, model=model)
        except Exception:
            logger.exception(
                "Conversation title generation failed conversation_id=%s", conversation_id
            )
            return session
        if not title or title == session["title"]:
            logger.info("Conversation title kept its preview conversation_id=%s", conversation_id)
            return session
        updated = store.save_generated_title(workspace, conversation_id, session["title"], title)
        logger.info("Conversation title generated conversation_id=%s", conversation_id)
        return updated

    def normalize_report(report):
        if "missing" in report or "notices" in report:
            report["missing"], report["notices"] = split_notes(
                report.get("missing"), report.get("notices")
            )
        return report

    def run_task(workspace, task_id, queued_at):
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
            target = (
                targets[0] if len(targets) == 1 else (task["template_id"] if not targets else None)
            )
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
                                    store.event(
                                        task_id, "assistant_message", {"text": message.content}
                                    )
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

    def run_classification(workspace: str, job_id: str, doc_ids: list[str] | None):
        store.set_classification(job_id, "running")
        try:
            mem_docs = {m["document_id"] for m in store.memories(workspace)}
            candidates = [
                d for d in store.documents(workspace) if d["id"] not in mem_docs
            ]
            if doc_ids:
                wanted = set(doc_ids)
                candidates = [d for d in candidates if d["id"] in wanted]

            llm = None
            if settings.api_key and model is None:
                llm = ChatOpenAI(
                    model=settings.model,
                    api_key=settings.api_key,
                    base_url=settings.base_url,
                    use_responses_api=False,
                    timeout=min(settings.model_timeout, 25),
                    max_retries=0,
                )

            results = []
            for summary in candidates:
                doc = store.document(workspace, summary["id"])
                base_meta = classify_document(doc["name"], doc["role"], doc["blocks"])
                doc_type = base_meta["doc_type"]
                data_types = base_meta["data_types"]
                doc_summary = base_meta["summary"]

                if llm is not None:
                    sample_text = "\n".join(
                        b["text"] for b in doc["blocks"] if b["text"].strip()
                    )[:1600]
                    prompt = (
                        "请对以下文档进行智能分类与数据类型识别，仅返回 JSON 对象，"
                        '格式为 {"doc_type":"简短中文类别(4-8字)","data_types":["类型1","类型2"],'
                        '"summary":"一句话结构与主题摘要(30字以内)"}。\n'
                        f"文件名：{doc['name']}\n角色：{doc['role']}\n内容摘录：\n{sample_text}"
                    )
                    try:
                        resp = llm.invoke(prompt)
                        raw = str(resp.content).strip()
                        start = raw.find("{")
                        end = raw.rfind("}")
                        if start != -1 and end > start:
                            parsed_json = json.loads(raw[start : end + 1])
                            if isinstance(parsed_json.get("doc_type"), str) and parsed_json[
                                "doc_type"
                            ].strip():
                                doc_type = parsed_json["doc_type"].strip()[:20]
                            if isinstance(parsed_json.get("data_types"), list):
                                merged_types = [
                                    str(x).strip()[:16]
                                    for x in parsed_json["data_types"]
                                    if str(x).strip()
                                ]
                                if merged_types:
                                    data_types = list(
                                        dict.fromkeys(merged_types + data_types)
                                    )[:6]
                            if isinstance(parsed_json.get("summary"), str) and parsed_json[
                                "summary"
                            ].strip():
                                doc_summary = parsed_json["summary"].strip()[:80]
                    except Exception:
                        logger.debug("LLM classification fallback for %s", doc["id"])

                store.update_document_classification(
                    workspace, doc["id"], doc_type, data_types, doc_summary
                )
                results.append(
                    {
                        "document_id": doc["id"],
                        "name": doc["name"],
                        "role": doc["role"],
                        "doc_type": doc_type,
                        "data_types": data_types,
                        "summary": doc_summary,
                    }
                )
            store.set_classification(job_id, "completed", items=results)
        except Exception:
            logger.exception("Classification job %s failed", job_id)
            store.set_classification(job_id, "failed", error="文档分类识别失败，请稍后重试")

    @asynccontextmanager
    async def lifespan(app):
        with business_logging(settings):
            with store.connect() as conn:
                conn.execute(
                    "UPDATE tasks SET status='interrupted',error=? "
                    "WHERE status IN ('queued','running')",
                    ("服务已重启，当前任务中断，请重新发送",),
                )
                conn.execute(
                    "UPDATE classifications SET status='failed',error=? "
                    "WHERE status IN ('queued','running')",
                    ("服务已重启，分类任务中断",),
                )
            app.state.slots = BoundedSemaphore(8)
            with (
                ThreadPoolExecutor(max_workers=2, thread_name_prefix="folio") as executor,
                ThreadPoolExecutor(max_workers=2, thread_name_prefix="folio-title") as titles,
            ):
                app.state.executor = executor
                app.state.title_executor = titles
                yield

    app = FastAPI(title="Folio Document Agent", version="0.3.0", lifespan=lifespan)
    app.state.store = store

    @app.exception_handler(KeyError)
    async def not_found(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=404, content={"detail": str(exc.args[0])})

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(ConversationBusy)
    async def busy(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "harness": "deepagents",
            "model": settings.model,
            "model_configured": bool(settings.api_key or model),
        }

    @app.post("/api/workspaces", status_code=201)
    def create_workspace(body: WorkspaceInput):
        return store.create_workspace(body.name)

    @app.get("/api/workspaces")
    def workspaces():
        return store.workspaces()

    @app.post("/api/workspaces/{workspace}/seed", status_code=201)
    def seed_workspace(workspace: str):
        store.workspace(workspace)
        return seed_campus_workspace(store, workspace)

    @app.get("/api/settings")
    def get_settings():
        return {
            "model": settings.model,
            "base_url": settings.base_url,
            "configured": bool(settings.api_key or model),
        }

    @app.post("/api/settings/models")
    def list_models(body: ModelListInput):
        parsed = urlparse(body.base_url)
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("接口地址格式不正确")
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("远程接口需使用 HTTPS，仅本地接口支持 HTTP")
        api_key = body.api_key.strip() or settings.api_key
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        request = urllib.request.Request(f"{body.base_url.rstrip('/')}/models", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            if exc.code in {401, 403}:
                raise HTTPException(502, "模型服务认证失败，请检查 API Key")
            if exc.code == 404:
                raise HTTPException(502, "模型列表接口不存在，请填写服务商 API 根地址")
            raise HTTPException(502, f"模型服务请求失败（HTTP {exc.code}）")
        except (urllib.error.URLError, TimeoutError):
            raise HTTPException(502, "无法连接模型服务，请检查接口地址或网络")
        except (json.JSONDecodeError, ValueError):
            raise HTTPException(502, "模型服务返回的数据格式不正确")
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise HTTPException(502, "模型服务返回的数据格式不正确")
        models = []
        for item in payload["data"]:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
                model_id = item["id"].strip()
                if model_id not in models:
                    models.append(model_id)
        return {"models": models}

    @app.put("/api/settings")
    def save_settings(body: ProviderInput):
        parsed = urlparse(body.base_url)
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("接口地址格式不正确")
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError("远程接口需使用 HTTPS，仅本地接口支持 HTTP")
        with store.connect() as conn:
            if conn.execute("SELECT 1 FROM tasks WHERE status IN ('running','queued')").fetchone():
                raise HTTPException(409, "当前有任务正在运行，请稍后再修改模型配置")
        saved = {
            "model": body.model.strip(),
            "base_url": body.base_url.rstrip("/"),
            "api_key": body.api_key.strip() or settings.api_key,
        }
        if not saved["model"]:
            raise ValueError("请填写模型标识")
        temp = provider_file.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as file:
            json.dump(saved, file)
        temp.replace(provider_file)
        settings.model, settings.base_url, settings.api_key = (
            saved["model"],
            saved["base_url"],
            saved["api_key"],
        )
        return get_settings()

    @app.get("/api/workspaces/{workspace}/conversations")
    def conversations(workspace: str):
        return store.conversations(workspace)

    @app.post("/api/workspaces/{workspace}/conversations", status_code=201)
    def create_conversation(workspace: str, body: WorkspaceInput):
        return store.create_conversation(workspace, body.name)

    @app.get("/api/workspaces/{workspace}/conversations/{conversation_id}")
    def conversation_detail(workspace: str, conversation_id: str):
        session = store.conversation(workspace, conversation_id)
        schedule_title(workspace, conversation_id)
        return {
            **session,
            "tasks": [
                get_task(workspace, t["id"])
                for t in store.conversation_tasks(workspace, conversation_id)
            ],
        }

    @app.post("/api/workspaces/{workspace}/conversations/{conversation_id}/title")
    def generate_conversation_title(workspace: str, conversation_id: str):
        job = schedule_title(workspace, conversation_id)
        return job.result() if job else make_title(workspace, conversation_id)

    @app.delete("/api/workspaces/{workspace}/conversations/{conversation_id}")
    def delete_conversation(workspace: str, conversation_id: str):
        store.delete_conversation(workspace, conversation_id)
        return {"deleted": conversation_id}

    @app.get("/api/workspaces/{workspace}/memories")
    def memories(workspace: str):
        return store.memories(workspace)

    @app.put("/api/workspaces/{workspace}/memories")
    def remember(workspace: str, body: MemoryInput):
        if not body.label.strip() or not body.value.strip():
            raise ValueError("请填写标题和具体内容")
        return store.remember(workspace, body.label.strip(), body.value.strip())

    @app.delete("/api/workspaces/{workspace}/memories/{memory_id}")
    def delete_memory(workspace: str, memory_id: str):
        store.delete_memory(workspace, memory_id)
        return {"deleted": memory_id}

    @app.get("/api/workspaces/{workspace}/documents")
    def list_documents(workspace: str):
        store.workspace(workspace)
        return store.documents(workspace)

    @app.post("/api/workspaces/{workspace}/documents", status_code=201)
    async def upload(
        workspace: str,
        file: UploadFile = File(...),
        role: Literal["source", "template"] = Form("source"),
    ):
        store.workspace(workspace)
        name = Path(file.filename or "file").name
        suffix = Path(name).suffix.lower()
        if suffix not in SUPPORTED:
            raise HTTPException(415, "仅支持上传 .docx、.xlsx、.md、.txt 文件")
        content = await file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, "文件体积超出限制")
        started_at = perf_counter()
        logger.info(
            "Upload parse started workspace=%s file=%r role=%s bytes=%d",
            workspace,
            name,
            role,
            len(content),
        )
        try:
            document = await run_in_threadpool(store.add_document, workspace, name, role, content)
        except Exception as exc:
            logger.exception(
                "Upload parse failed workspace=%s file=%r duration_ms=%.1f",
                workspace,
                name,
                (perf_counter() - started_at) * 1000,
            )
            if isinstance(exc, (KeyError, ValueError)):
                raise
            raise HTTPException(422, "无法解析该文件，请确认文件未损坏且未加密") from exc
        logger.info(
            "Upload parse completed workspace=%s file=%r document_id=%s blocks=%d duration_ms=%.1f",
            workspace,
            name,
            document["id"],
            document["block_count"],
            (perf_counter() - started_at) * 1000,
        )
        return document

    @app.get("/api/workspaces/{workspace}/documents/{document_id}")
    def read_document(
        workspace: str,
        document_id: str,
        offset: int = 0,
        limit: int = 60,
        address: str | None = None,
    ):
        if address:
            blocks = store.document(workspace, document_id)["blocks"]
            offset = next((i for i, b in enumerate(blocks) if b["address"] == address), offset)
        return DocumentTools(store, workspace, "").read(document_id, offset, limit)

    @app.get("/api/workspaces/{workspace}/documents/{document_id}/download")
    def download_document(workspace: str, document_id: str):
        document = store.document(workspace, document_id)
        return FileResponse(document["path"], filename=document["name"])

    @app.delete("/api/workspaces/{workspace}/documents/{document_id}")
    def delete_document(workspace: str, document_id: str):
        store.archive_document(workspace, document_id)
        return {"id": document_id, "deleted": document_id}

    @app.post("/api/workspaces/{workspace}/classify", status_code=202)
    def submit_classification(workspace: str, body: ClassifyInput | None = None):
        """Async intelligent document classification and data-type recognition API."""
        store.workspace(workspace)
        if not app.state.slots.acquire(blocking=False):
            raise HTTPException(429, "当前任务较多，请稍后再试")
        try:
            job = store.create_classification(workspace)
            doc_ids = body.document_ids if body else None
            future = app.state.executor.submit(run_classification, workspace, job["id"], doc_ids)
            future.add_done_callback(lambda _: app.state.slots.release())
        except BaseException:
            app.state.slots.release()
            raise
        return job

    @app.get("/api/workspaces/{workspace}/classify/{job_id}")
    def get_classification(workspace: str, job_id: str):
        return store.classification(workspace, job_id)

    @app.get("/api/workspaces/{workspace}/extractions")
    def list_extractions(workspace: str):
        return store.extractions(workspace)

    @app.delete("/api/workspaces/{workspace}/extractions/{extraction_id}")
    def delete_extraction(workspace: str, extraction_id: str):
        store.delete_extraction(workspace, extraction_id)
        return {"deleted": extraction_id}

    @app.get("/api/workspaces/{workspace}/extractions/export")
    def export_extractions(workspace: str):
        records = store.extractions(workspace)
        if not records:
            raise HTTPException(404, "当前空间暂无已入库的提取数据")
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
        return FileResponse(
            tmp_path,
            filename="提取记录.xlsx",
            background=BackgroundTask(lambda: tmp_path.unlink(missing_ok=True)),
        )

    @app.post("/api/workspaces/{workspace}/tasks", status_code=202)
    def submit_task(workspace: str, body: TaskInput):
        if not settings.api_key and model is None:
            raise HTTPException(
                503, "尚未配置 API Key，请在设置中填写，或在 .env 中配置 FOLIO_API_KEY"
            )
        if not app.state.slots.acquire(blocking=False):
            raise HTTPException(429, "当前任务较多，请稍后再试")
        try:
            task = store.create_task(
                workspace,
                body.instruction,
                body.template_id,
                body.conversation_id,
                body.clear_template,
            )
            queued_at = perf_counter()
            logger.info(
                "Task queued workspace=%s task_id=%s conversation_id=%s",
                workspace,
                task["id"],
                task["conversation_id"],
            )
            future = app.state.executor.submit(run_task, workspace, task["id"], queued_at)
            future.add_done_callback(lambda _: app.state.slots.release())
        except BaseException:
            app.state.slots.release()
            raise
        if task["conversation_id"]:
            schedule_title(workspace, task["conversation_id"])
            task["conversation_title"] = store.conversation(workspace, task["conversation_id"])[
                "title"
            ]
        return task

    @app.get("/api/workspaces/{workspace}/tasks/{task_id}")
    def get_task(workspace: str, task_id: str):
        task = store.task(workspace, task_id)
        task["artifacts"] = store.artifacts(workspace, task_id)
        for artifact in task["artifacts"]:
            normalize_report(artifact["report"])
            artifact["download_url"] = (
                f"/api/workspaces/{workspace}/artifacts/{artifact['id']}/download"
            )
        return task

    @app.get("/api/workspaces/{workspace}/tasks/{task_id}/stream")
    async def stream_task(workspace: str, task_id: str, request: Request, after: int = 0):
        task = await run_in_threadpool(store.task, workspace, task_id)
        conversation_id = task["conversation_id"]
        job = await run_in_threadpool(schedule_title, workspace, conversation_id)
        resume = request.headers.get("last-event-id", "")
        cursor = max(after, int(resume) if resume.isdecimal() and len(resume) < 19 else 0)

        def message(kind, payload, sequence=None):
            prefix = f"id: {sequence}\n" if sequence is not None else ""
            return f"{prefix}event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

        async def stream():
            nonlocal cursor
            status_sent = False
            title = None
            idle = 0
            while True:
                current = await run_in_threadpool(store.task, workspace, task_id)
                rows = await run_in_threadpool(store.events, task_id, cursor)
                if rows:
                    cursor = rows[-1]["seq"]
                    yield message("events", rows, cursor)
                    idle = 0
                    if len(rows) == 200:
                        continue
                if conversation_id:
                    session = await run_in_threadpool(
                        store.conversation, workspace, conversation_id
                    )
                    if title != session["title"]:
                        title = session["title"]
                        yield message("title", {"id": conversation_id, "title": title})
                if current["status"] not in {"queued", "running"}:
                    if not status_sent:
                        result = await run_in_threadpool(get_task, workspace, task_id)
                        if result["result"]:
                            result["result"].pop("artifacts", None)
                        yield message("task", result)
                        status_sent = True
                    if job is None or job.done():
                        if conversation_id:
                            session = await run_in_threadpool(
                                store.conversation, workspace, conversation_id
                            )
                            if title != session["title"]:
                                yield message(
                                    "title", {"id": conversation_id, "title": session["title"]}
                                )
                        yield message("done", {})
                        return
                idle += 1
                if idle >= 16:
                    yield ": heartbeat\n\n"
                    idle = 0
                await sleep(0.75)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/workspaces/{workspace}/tasks/{task_id}/events")
    def events(workspace: str, task_id: str, after: int = 0):
        store.task(workspace, task_id)
        return store.events(task_id, after)

    @app.get("/api/workspaces/{workspace}/artifacts/{artifact_id}/download")
    def download(workspace: str, artifact_id: str):
        artifact = store.artifact(workspace, artifact_id)
        return FileResponse(artifact["path"], filename=artifact["name"])

    @app.get("/api/workspaces/{workspace}/artifacts/{artifact_id}")
    def read_artifact(workspace: str, artifact_id: str, offset: int = 0, limit: int = 60):
        artifact = store.artifact(workspace, artifact_id)
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("分页参数无效")
        path = Path(artifact["path"])
        report = json.loads(artifact["report"])
        if path.suffix == ".json":
            blocks = [
                {
                    "address": (
                        f"{f['record_group']} · {f['address']}"
                        if f.get("record_group")
                        else f["address"]
                    ),
                    "text": str(f["value"]),
                }
                for f in report.get("fields", [])
            ]
        else:
            blocks = parse(path)
        return {
            "name": artifact["name"],
            "report": normalize_report(report),
            "total": len(blocks),
            "blocks": blocks[offset : offset + limit],
        }

    frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if frontend.is_dir():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")

    return app


app = create_app()
