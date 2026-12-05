"""Persist and retry task completion while a checkpoint database is temporarily busy."""

import logging
import sqlite3
from time import sleep

from folio.errors import NotFoundError
from folio.storage.checkpoints import finalize_turn

logger = logging.getLogger(__name__)


def retry_busy(operation, workspace, task, *, completion=False):
    delay = 0.1
    waiting = False
    while True:
        try:
            return operation()
        except Exception as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if not completion and code not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise
            if not waiting:
                logger.warning(
                    "Task completion waiting for storage workspace=%s task_id=%s error_type=%s",
                    workspace, task, type(exc).__name__,
                )
                waiting = True
            # The worker retains ownership and its queue slot until the durable intent is
            # applied. A process exit instead leaves that intent for startup recovery.
            sleep(delay)
            delay = min(delay * 2, 2)


def complete_task(store, workspace, task, *, status, result=None, error=None, duration_ms=None):
    retry_busy(
        lambda: store.stage_task_completion(workspace, task, status, result, error, duration_ms),
        workspace, task,
    )
    resume_completion(store, workspace, task)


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

    retry_busy(apply, workspace, task, completion=True)


def recover_abandoned_task(store, workspace, task):
    """Future callbacks compensate unexpected worker failures before releasing ownership."""
    def recover():
        try:
            pending = store.pending_task_completion(workspace, task)
            state = store.task(workspace, task)
        except NotFoundError:
            return
        if pending is not None or state["status"] not in {"queued", "running"}:
            resume_completion(store, workspace, task)
        else:
            complete_task(
                store, workspace, task, status="failed",
                error="任务执行中断，状态已恢复，请重新发送",
            )

    retry_busy(recover, workspace, task, completion=True)
