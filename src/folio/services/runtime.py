import logging
import sqlite3
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager, closing, contextmanager, nullcontext
from threading import BoundedSemaphore, Event, Lock
from time import perf_counter

from langgraph.errors import GraphBubbleUp

from folio.config import Settings
from folio.errors import ConversationBusy, NotFoundError
from folio.logging_config import business_logging
from folio.services.imports import DocumentImports
from folio.services.provider import ProviderSettings
from folio.services.task_completion import complete_task, recover_abandoned_task
from folio.services.titles import ConversationTitles
from folio.storage.checkpoints import recover_turns
from folio.storage.cleanup import drain_cleanup, recover_document_imports
from folio.store import Store

logger = logging.getLogger(__name__)


class JobQueueFull(Exception):
    pass


class TaskCancelled(GraphBubbleUp):
    """Propagate cancellation through nested LangGraph tool calls."""


@contextmanager
def _data_directory_lock(root):
    # A separate database holds the OS lock without blocking application transactions.
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "server-lock.sqlite", timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            raise RuntimeError("该数据目录已有 Folio 服务运行，请使用单个 API 进程") from None
        yield


class TaskCancellation:
    def __init__(self):
        self.requested = Event()
        self.lock = Lock()
        self.phase = "queued"

    @property
    def completing(self) -> bool:
        return self.phase == "completing"

    @completing.setter
    def completing(self, value: bool) -> None:
        if value:
            self.phase = "completing"

    def check(self):
        if self.requested.is_set():
            raise TaskCancelled()


class _QueueSlot:
    def __init__(self, semaphore):
        self.semaphore = semaphore
        self.lock = Lock()
        self.released = False

    def release(self):
        with self.lock:
            if not self.released:
                self.released = True
                self.semaphore.release()


class Runtime:
    def __init__(self, settings: Settings, model):
        self._initial_settings = settings
        self.model = model
        self.max_upload_bytes = settings.max_upload_bytes
        self._task_jobs: dict[tuple[str, str], tuple[TaskCancellation, Future]] = {}
        self._task_jobs_lock = Lock()
        self._task_slots: dict[tuple[str, str], _QueueSlot] = {}
        self._shutdown = Event()
        self._memory_confirmation_lock = Lock()

    @asynccontextmanager
    async def lifespan(self, app):
        initial = self._initial_settings
        with _data_directory_lock(initial.data_dir), ExitStack() as resources:
            self.store = Store(initial.data_dir)
            app.state.store = self.store
            self.provider = ProviderSettings(
                initial, self.store, injected_model=self.model is not None
            )
            settings = self.provider.snapshot()
            resources.enter_context(business_logging(settings))
            self.imports = resources.enter_context(DocumentImports(self.store).running())
            recover_document_imports(self.store)
            recover_turns(self.store)
            self.store.interrupt_pending_jobs()
            for workspace in self.store.workspaces():
                drain_cleanup(self.store, workspace["id"])
            self._slots = BoundedSemaphore(settings.task_workers + settings.max_queued_tasks)
            with (
                ThreadPoolExecutor(max_workers=2, thread_name_prefix="folio-title") as titles,
                ThreadPoolExecutor(
                    max_workers=settings.task_workers, thread_name_prefix="folio"
                ) as executor,
            ):
                self._executor = executor
                self.titles = ConversationTitles(self.store, self.provider, self.model, titles)
                try:
                    yield
                finally:
                    self._shutdown.set()
                    with self._task_jobs_lock:
                        active_jobs = list(self._task_jobs.values())
                    for cancellation, future in active_jobs:
                        cancellation.requested.set()
                        future.cancel()

    def enqueue(self, create_job, run_job, *, cancellation: TaskCancellation | None = None):
        slots = self._slots
        if not slots.acquire(blocking=False):
            # A published terminal state may precede the Future callback by a few moments.
            # Capacity follows business completion; cleanup must not cause a spurious 429.
            self._release_terminal_slots()
            if not slots.acquire(blocking=False):
                raise JobQueueFull("当前任务较多，请稍后再试")
        ticket = _QueueSlot(slots)
        try:
            with self._task_jobs_lock if cancellation is not None else nullcontext():
                job = create_job()
                future = self._executor.submit(run_job, job, perf_counter())
                if cancellation is not None:
                    key = job["workspace"], job["id"]
                    self._task_jobs[key] = cancellation, future
                    self._task_slots[key] = ticket
        except BaseException:
            ticket.release()
            raise

        def release_slot(finished):
            try:
                if not finished.cancelled() and finished.exception() is not None:
                    if cancellation is not None:
                        logger.error(
                            "Task worker completion failed workspace=%s task_id=%s error_type=%s",
                            *key, type(finished.exception()).__name__,
                        )
                        recover_abandoned_task(self.store, *key)
                    else:
                        logger.error(
                            "Background worker failed error_type=%s",
                            type(finished.exception()).__name__,
                        )
            finally:
                if cancellation is not None:
                    with self._task_jobs_lock:
                        if self._task_jobs.get(key, (None, None))[1] is finished:
                            self._task_jobs.pop(key, None)
                            self._task_slots.pop(key, None)
                ticket.release()

        future.add_done_callback(release_slot)
        return job

    def _release_terminal_slots(self):
        with self._task_jobs_lock:
            tickets = list(self._task_slots.items())
        for (workspace, task_id), ticket in tickets:
            try:
                active = self.store.task(workspace, task_id)["status"] in {"queued", "running"}
            except NotFoundError:
                active = False
            if (
                not active
                or self.store.pending_files(workspace, task_id)
                or self.store.pending_sessions(workspace, task_id)
            ):
                ticket.release()

    def retry_task_recovery(self, workspace, task_id):
        self.store.task(workspace, task_id)

        def create():
            if (workspace, task_id) in self._task_jobs:
                raise ConversationBusy("任务仍在收尾，请稍后重试恢复")
            return self.store.begin_task_recovery(workspace, task_id)

        cancellation = TaskCancellation()
        cancellation.completing = True
        return self.enqueue(
            create, lambda _task, _queued: recover_abandoned_task(self.store, workspace, task_id),
            cancellation=cancellation,
        )

    def decide_memory(self, workspace, task, request_id, approved):
        with self._memory_confirmation_lock:
            self.store.decide_memory(workspace, task, request_id, approved)

    def request_task_cancel(self, workspace: str, task_id: str):
        queued = False
        paused = None
        paused_session = None
        with self._task_jobs_lock:
            job = self._task_jobs.get((workspace, task_id))
            task = self.store.task(workspace, task_id)
            if task["status"] not in {"queued", "running"}:
                return
            if job is None or job[1].done():
                paused = self.store.pending_files(workspace, task_id)
                paused_session = self.store.pending_sessions(workspace, task_id)
            else:
                cancellation, future = job
                with cancellation.lock:
                    phase = cancellation.phase
                    if phase == "completing":
                        raise ConversationBusy(
                            "任务已进入提交或恢复阶段，无法取消，请等待完成或重试恢复"
                        )
                    if phase != "paused":
                        cancellation.requested.set()
                        queued = phase == "queued"
                        if queued:
                            cancellation.phase = "cancelled_before_start"
                if phase == "paused":
                    paused = self.store.pending_files(workspace, task_id)
                    paused_session = self.store.pending_sessions(workspace, task_id)
            if paused:
                self.store.decide_files(workspace, task_id, paused["id"], False)
            if paused_session:
                self.store.decide_sessions(workspace, task_id, paused_session["id"], False)
        if paused or paused_session:
            complete_task(self.store, workspace, task_id, status="cancelled")
        elif queued:
            future.cancel()
            if task["status"] == "running":  # A resumed turn can be cancelled while queued.
                complete_task(self.store, workspace, task_id, status="cancelled")
            else:
                try:
                    if self.store.task(workspace, task_id)["status"] == "queued":
                        self.store.finish_task(workspace, task_id, "cancelled")
                except NotFoundError:
                    return
