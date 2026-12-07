"""Durable turn boundaries for LangGraph's separate checkpoint database."""

import logging
import sqlite3
from contextlib import closing

from langgraph.checkpoint.sqlite import SqliteSaver

from folio.errors import NotFoundError

_TABLES = ("checkpoints", "writes")
logger = logging.getLogger(__name__)


def _setup(connection):
    SqliteSaver(connection).setup()
    connection.execute(
        "CREATE TABLE IF NOT EXISTS folio_turns ("
        "workspace TEXT NOT NULL, task TEXT PRIMARY KEY, thread TEXT NOT NULL UNIQUE)"
    )
    for table in _TABLES:
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS folio_saved_{table} AS "
            f"SELECT CAST(NULL AS TEXT) AS recovery_task, * FROM {table} WHERE 0"
        )
        saved_cols = {
            r[1] for r in connection.execute(f"PRAGMA table_info(folio_saved_{table})")
        }
        for col in connection.execute(f"PRAGMA table_info({table})"):
            if col[1] not in saved_cols:
                col_type = col[2] or "BLOB"
                connection.execute(
                    f'ALTER TABLE folio_saved_{table} ADD COLUMN "{col[1]}" {col_type}'
                )
        connection.execute(
            f"CREATE INDEX IF NOT EXISTS folio_saved_{table}_by_task "
            f"ON folio_saved_{table}(recovery_task)"
        )
    connection.commit()


def begin_turn(connection, store, workspace, task, thread):
    """Commit the input state before the model can write a single checkpoint."""
    _setup(connection)
    previous = connection.execute(
        "SELECT task FROM folio_turns WHERE workspace=? AND thread=?", (workspace, thread)
    ).fetchone()
    if previous:
        status = store.task(workspace, previous[0])["status"]
        if status in {"queued", "running"}:
            raise RuntimeError("对话仍有尚未结束的任务")
        finish_turn(connection, workspace, previous[0], rollback=status != "completed")
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("INSERT INTO folio_turns VALUES (?,?,?)", (workspace, task, thread))
        for table in _TABLES:
            columns = ",".join(
                f'"{r[1]}"' for r in connection.execute(f"PRAGMA table_info({table})")
            )
            connection.execute(
                f"INSERT INTO folio_saved_{table} (recovery_task,{columns}) "
                f"SELECT ?,{columns} FROM {table} WHERE thread_id=?",
                (task, thread),
            )


def finish_turn(connection, workspace, task, *, rollback, release=True):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT thread FROM folio_turns WHERE workspace=? AND task=?", (workspace, task)
        ).fetchone()
        if row is None:
            return
        for table in _TABLES:
            if rollback:
                columns = ",".join(f'"{r[1]}"' for r in connection.execute(
                    f"PRAGMA table_info({table})"
                ))
                connection.execute(f"DELETE FROM {table} WHERE thread_id=?", (row[0],))
                connection.execute(
                    f"INSERT INTO {table} ({columns}) SELECT {columns} "
                    f"FROM folio_saved_{table} WHERE recovery_task=?", (task,)
                )
            if release:
                connection.execute(
                    f"DELETE FROM folio_saved_{table} WHERE recovery_task=?", (task,)
                )
        if release:
            connection.execute(
                "DELETE FROM folio_turns WHERE workspace=? AND task=?", (workspace, task)
            )


def recover_turns(store):
    """A committed business result wins; every other unfinished turn is restored."""
    for workspace in store.workspaces():
        store.interrupt_recovery_attempts(workspace["id"])
    path = store.root / "checkpoints.sqlite"
    if not path.exists():
        return
    with closing(sqlite3.connect(path)) as connection:
        _setup(connection)
        turns = connection.execute("SELECT workspace,task FROM folio_turns").fetchall()
        recorded = set(turns)
        for workspace, task in turns:
            try:
                status = store.task(workspace, task)["status"]
            except NotFoundError:
                # Deleted conversations must not be resurrected from their recovery copies.
                status = "completed"
            if status == "recovery_failed":
                # Keep matching model state and intent for an explicit recovery attempt.
                continue
            if status in {"running", "queued"}:
                # Retain the journal until the business rollback is durable too. Repeating
                # recovery after another process exit therefore restores the same boundary.
                finish_turn(connection, workspace, task, rollback=True, release=False)
                store.finish_task(
                    workspace, task, "interrupted", error="服务已重启，当前任务中断，请重新发送"
                )
                finish_turn(connection, workspace, task, rollback=False)
            else:
                finish_turn(connection, workspace, task, rollback=status != "completed")
        # Releases without a turn journal cannot prove which tool receipts were committed.
        # Keep their business history, but never feed an unverified interrupted state back.
        for workspace in store.workspaces():
            for task in store.active_tasks(workspace["id"]):
                if task["status"] == "running" and (workspace["id"], task["id"]) not in recorded:
                    SqliteSaver(connection).delete_thread(task["conversation_id"] or task["id"])
                    logger.warning(
                        "Legacy interrupted model context reset workspace=%s task_id=%s",
                        workspace["id"], task["id"],
                    )


def finalize_turn(store, workspace, task, *, completed, release=True):
    path = store.root / "checkpoints.sqlite"
    if path.exists():
        with closing(sqlite3.connect(path, timeout=1)) as connection:
            _setup(connection)
            finish_turn(connection, workspace, task, rollback=not completed, release=release)
