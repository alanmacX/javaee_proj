import json
from asyncio import sleep

from starlette.concurrency import run_in_threadpool

from folio.errors import NotFoundError
from folio.services.artifacts import task_detail
from folio.services.runtime import Runtime
from folio.services.trace import event_references


async def task_event_stream(
    runtime: Runtime, workspace: str, task_id: str, after: int, resume: str
):
    store = runtime.store
    task = await run_in_threadpool(store.task, workspace, task_id)
    conversation_id = task["conversation_id"]
    job = None
    if task["status"] != "cancelled":
        job = await run_in_threadpool(runtime.titles.schedule, workspace, conversation_id)
    cursor = max(after, int(resume) if resume.isdecimal() and len(resume) < 19 else 0)

    def message(kind, payload, sequence=None):
        prefix = f"id: {sequence}\n" if sequence is not None else ""
        return f"{prefix}event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def stream():
        nonlocal cursor
        status_sent = False
        title = None
        idle = 0
        while not runtime._shutdown.is_set():
            try:
                current = await run_in_threadpool(store.task, workspace, task_id)
                rows = await run_in_threadpool(store.events, workspace, task_id, cursor)
            except NotFoundError:
                yield message("done", {})
                return
            if rows:
                rows = await run_in_threadpool(event_references, store, workspace, rows)
            if rows:
                cursor = rows[-1]["seq"]
                yield message("events", rows, cursor)
                idle = 0
                if len(rows) == 200:
                    continue
            if conversation_id:
                try:
                    session = await run_in_threadpool(
                        store.conversation, workspace, conversation_id
                    )
                except NotFoundError:
                    yield message("done", {})
                    return
                if title != session["title"]:
                    title = session["title"]
                    yield message("title", {"id": conversation_id, "title": title})
            if current["status"] == "running" and (
                await run_in_threadpool(store.pending_files, workspace, task_id)
                or await run_in_threadpool(store.pending_sessions, workspace, task_id)
            ):
                result = await run_in_threadpool(task_detail, store, workspace, task_id)
                if result.get("file_confirmation") or result.get("session_confirmation"):
                    yield message("task", result)
                    yield message("done", {})
                    return
            if current["status"] not in {"queued", "running"}:
                if not status_sent:
                    result = await run_in_threadpool(task_detail, store, workspace, task_id)
                    if result["result"]:
                        result["result"].pop("artifacts", None)
                    yield message("task", result)
                    status_sent = True
                if current["status"] == "cancelled" or job is None or job.done():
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
            active_run = current["status"] == "running"
            if idle >= (60 if active_run else 16):
                yield ": heartbeat\n\n"
                idle = 0
            await sleep(0.2 if active_run else 0.75)

    return stream()
