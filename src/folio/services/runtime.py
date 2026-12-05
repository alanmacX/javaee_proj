from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager, nullcontext
from threading import BoundedSemaphore, Event, Lock
from time import perf_counter

from langgraph.errors import GraphBubbleUp

from folio.config import Settings
from folio.logging_config import business_logging
from folio.services.provider import ProviderSettings
from folio.services.titles import ConversationTitles
from folio.store import Store


class JobQueueFull(Exception):
    pass


class TaskCancelled(GraphBubbleUp):
    """Propagate cancellation through nested LangGraph tool calls."""


class TaskCancellation:
    def __init__(self):
        self.requested = Event()
        self.lock = Lock()

    def check(self):
        if self.requested.is_set():
            raise TaskCancelled()


class Runtime:
    def __init__(self, settings: Settings, model):
        self.store = Store(settings.data_dir)
        self.provider = ProviderSettings(settings, self.store, injected_model=model is not None)
        self.model = model
        self.max_upload_bytes = settings.max_upload_bytes
        self._task_jobs: dict[tuple[str, str], tuple[TaskCancellation, Future]] = {}
        self._task_jobs_lock = Lock()

    @asynccontextmanager
    async def lifespan(self, app):
        settings = self.provider.snapshot()
        with business_logging(settings):
            self.store.interrupt_pending_jobs()
            self._slots = BoundedSemaphore(settings.task_workers + settings.max_queued_tasks)
            with (
                ThreadPoolExecutor(max_workers=2, thread_name_prefix="folio-title") as titles,
                ThreadPoolExecutor(
                    max_workers=settings.task_workers, thread_name_prefix="folio"
                ) as executor,
            ):
                self._executor = executor
                self.titles = ConversationTitles(self.store, self.provider, self.model, titles)
                yield

    def enqueue(self, create_job, run_job, *, cancellation: TaskCancellation | None = None):
        slots = self._slots
        if not slots.acquire(blocking=False):
            raise JobQueueFull("当前任务较多，请稍后再试")
        try:
            with self._task_jobs_lock if cancellation is not None else nullcontext():
                job = create_job()
                future = self._executor.submit(run_job, job, perf_counter())
                if cancellation is not None:
                    key = job["workspace"], job["id"]
                    self._task_jobs[key] = cancellation, future
        except BaseException:
            slots.release()
            raise

        def release_slot(_):
            if cancellation is not None:
                with self._task_jobs_lock:
                    del self._task_jobs[key]
            slots.release()

        future.add_done_callback(release_slot)
        return job

    def request_task_cancel(self, workspace: str, task_id: str):
        with self._task_jobs_lock:
            job = self._task_jobs.get((workspace, task_id))
        if job is None:
            return
        cancellation, future = job
        with cancellation.lock:
            status = self.store.task(workspace, task_id)["status"]
            if status not in {"queued", "running"}:
                return
            if status == "queued":
                self.store.finish_task(task_id, "cancelled")
            cancellation.requested.set()
        if status == "queued":
            future.cancel()
