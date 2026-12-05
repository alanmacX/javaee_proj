from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from threading import BoundedSemaphore
from time import perf_counter

from folio.config import Settings
from folio.logging_config import business_logging
from folio.services.provider import ProviderSettings
from folio.services.titles import ConversationTitles
from folio.store import Store


class JobQueueFull(Exception):
    pass


class Runtime:
    def __init__(self, settings: Settings, model):
        self.store = Store(settings.data_dir)
        self.provider = ProviderSettings(settings, self.store, injected_model=model is not None)
        self.model = model
        self.max_upload_bytes = settings.max_upload_bytes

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

    def enqueue(self, create_job, run_job):
        slots = self._slots
        if not slots.acquire(blocking=False):
            raise JobQueueFull("当前任务较多，请稍后再试")
        try:
            job = create_job()
            future = self._executor.submit(run_job, job, perf_counter())
        except BaseException:
            slots.release()
            raise
        future.add_done_callback(lambda _: slots.release())
        return job
