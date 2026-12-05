"""Bounded storage retries and observable, explicitly retryable task recovery."""

import logging
import sqlite3
from time import monotonic, sleep

from folio.errors import NotFoundError
from folio.storage.checkpoints import finalize_turn

logger = logging.getLogger(__name__)
PREPARE_RETRY_SECONDS = 15
COMPLETION_RETRY_SECONDS = 30


class StorageRetryTimeout(RuntimeError):
    pass


def retry_busy(operation, workspace, task, *, timeout=COMPLETION_RETRY_SECONDS, check=None):
    deadline = monotonic() + timeout
    delay = 0.1
    waiting = False
    while True:
        if check is not None:
            check()
        try:
            return operation()
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if code not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise
            if not waiting:
                logger.warning(
                    "Task waiting for local storage workspace=%s task_id=%s error_type=%s",
                    workspace, task, type(exc).__name__,
                )
                waiting = True
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise StorageRetryTimeout("本地存储持续繁忙，请稍后重试恢复") from None
            sleep(min(delay, remaining))
            delay = min(delay * 2, 1)


def record_recovery_failure(store, workspace, task, exc):
    logger.error(
        "Task recovery requires retry workspace=%s task_id=%s error_type=%s",
        workspace, task, type(exc).__name__,
    )
    error = (
        "本地存储持续繁忙，恢复记录已保留，请重试恢复"
        if isinstance(exc, StorageRetryTimeout)
        else "本地任务状态恢复失败，恢复记录已保留，请重试恢复"
    )
    retry_busy(lambda: store.fail_task_recovery(workspace, task, error), workspace, task)
    return False


def complete_task(store, workspace, task, *, status, result=None, error=None, duration_ms=None):
    try:
        retry_busy(
            lambda: store.stage_task_completion(
                workspace, task, status, result, error, duration_ms
            ),
            workspace, task,
        )
        return resume_completion(store, workspace, task)
    except Exception as exc:
        return record_recovery_failure(store, workspace, task, exc)


def resume_completion(store, workspace, task):
    def apply():
        try:
            pending = store.pending_task_completion(workspace, task)
        except NotFoundError:
            # Deletion owns checkpoint cleanup; never restore a deleted conversation here.
            finalize_turn(store, workspace, task, completed=True)
            return
        if pending is not None:
            if pending["status"] != "completed":
                finalize_turn(store, workspace, task, completed=False, release=False)
            store.finish_task(workspace, task, **pending)
        finalize_turn(store, workspace, task, completed=True)

    try:
        retry_busy(apply, workspace, task)
        return True
    except Exception as exc:
        return record_recovery_failure(store, workspace, task, exc)


def recover_abandoned_task(store, workspace, task):
    """Future callbacks compensate unexpected worker failures before releasing ownership."""
    try:
        pending = store.pending_task_completion(workspace, task)
        state = store.task(workspace, task)
        if state["status"] == "recovery_failed":
            return
        if pending is not None or state["status"] not in {"queued", "running"}:
            resume_completion(store, workspace, task)
        else:
            complete_task(
                store, workspace, task, status="failed",
                error="任务执行中断，状态已恢复，请重新发送",
            )

    except NotFoundError:
        return
    except Exception as exc:
        record_recovery_failure(store, workspace, task, exc)
