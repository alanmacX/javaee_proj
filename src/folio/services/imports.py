from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import BoundedSemaphore, Lock
from uuid import uuid4

from folio.errors import NotFoundError
from folio.services.documents import upload_document


class ImportsBusy(Exception):
    pass


class DocumentImports:
    """Keep parsing off the HTTP request and out of the Agent worker pool."""

    def __init__(self, store):
        self.store = store
        self._jobs = OrderedDict()
        self._lock = Lock()
        self._slots = BoundedSemaphore(12)

    @contextmanager
    def running(self):
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="folio-import") as executor:
            self._executor = executor
            yield self

    def submit(self, workspace, name, role, file, size, operation_id):
        if not self._slots.acquire(blocking=False):
            raise ImportsBusy("文件处理队列已满，请稍后重试")
        key = workspace, uuid4().hex
        receipt = {"id": key[1], "status": "processing"}
        try:
            with self._lock:
                self._jobs[key] = receipt
                try:
                    self._executor.submit(
                        self._process, key, name, role, file, size, operation_id,
                    )
                except BaseException:
                    del self._jobs[key]
                    raise
        except BaseException:
            self._slots.release()
            raise
        return receipt

    def _process(self, key, name, role, file, size, operation_id):
        result = {"id": key[1], "status": "failed", "error": "文件处理失败，请重试"}
        try:
            with file:
                document = upload_document(
                    self.store, key[0], name, role, file, operation_id, size=size,
                )
            result = {"id": key[1], "status": "done", "document": document}
        except (ValueError, NotFoundError) as exc:
            result["error"] = str(exc)
        finally:
            with self._lock:
                self._jobs[key] = result
                self._jobs.move_to_end(key)
                if len(self._jobs) > 256:
                    oldest = next(
                        k for k, job in self._jobs.items() if job["status"] != "processing"
                    )
                    del self._jobs[oldest]
            self._slots.release()

    def get(self, workspace, job):
        with self._lock:
            found = self._jobs.get((workspace, job))
        if found is None:
            raise NotFoundError("未找到文件处理记录，请重试上传")
        return found
