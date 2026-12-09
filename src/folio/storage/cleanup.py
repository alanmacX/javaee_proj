import logging
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

logger = logging.getLogger(__name__)
_MANAGED_DOCUMENT = re.compile(r"[0-9a-f]{32}\.(?:docx|xlsx|md|txt|pdf)")


def discard_intermediate_artifacts(conn, workspace: str, task: str):
    versions = conn.execute(
        "SELECT id,path,json_extract(report,'$.kind') AS kind,"
        "json_extract(report,'$.base_artifact_id') AS base,"
        "json_extract(report,'$.parent_artifact_id') AS parent FROM artifacts "
        "WHERE workspace=? AND task=? ORDER BY rowid",
        (workspace, task),
    ).fetchall()
    intermediate = {row["base"] for row in versions} & {row["id"] for row in versions}
    if not intermediate:
        return
    # Retain the complete manual revision history and bases already used by another task.
    kinds = {row["id"]: row["kind"] for row in versions}
    for row in versions:
        if row["parent"]:
            intermediate.difference_update((row["id"], row["parent"]))
        if row["kind"] == "document_edit" and kinds.get(row["base"]) == "template_fill":
            # Free-form editing may move filled text. Its evidence belongs to the filled version.
            intermediate.discard(row["base"])
    external = conn.execute(
        "SELECT DISTINCT json_extract(a.report,'$.base_artifact_id') FROM artifacts a "
        "WHERE a.workspace=? AND a.task<>? AND json_extract(a.report,'$.base_artifact_id') "
        "IN (SELECT id FROM artifacts WHERE workspace=? AND task=?)",
        (workspace, task, workspace, task),
    )
    intermediate.difference_update(row[0] for row in external)
    # Each base was published before its successor. Reconnect surviving versions in one pass.
    ancestors = {}
    for row in versions:
        base = row["base"]
        if row["id"] in intermediate:
            ancestors[row["id"]] = ancestors.get(base, base)
            conn.execute(
                "INSERT OR IGNORE INTO pending_cleanup(workspace,kind,target) VALUES(?,'output',?)",
                (workspace, row["path"]),
            )
            conn.execute(
                "DELETE FROM artifacts WHERE workspace=? AND task=? AND id=?",
                (workspace, task, row["id"]),
            )
        elif base in ancestors:
            conn.execute(
                "UPDATE artifacts SET report=json_patch(report,json_object('base_artifact_id',?)) "
                "WHERE workspace=? AND task=? AND id=?",
                (ancestors[base], workspace, task, row["id"]),
            )


def discard_task_artifacts(conn, workspace: str, task: str, *, pending_only: bool = False):
    selection = "workspace=? AND task=?"
    if pending_only:
        selection += (
            " AND id IN (SELECT artifact_id FROM extractions "
            "WHERE workspace=artifacts.workspace AND task_id=artifacts.task AND pending=1)"
        )
    conn.execute(
        "INSERT OR IGNORE INTO pending_cleanup (workspace,kind,target) "
        f"SELECT workspace,'output',path FROM artifacts WHERE {selection}",
        (workspace, task),
    )
    conn.execute(f"DELETE FROM artifacts WHERE {selection}", (workspace, task))
    conn.execute(
        "DELETE FROM extractions WHERE workspace=? AND task_id=? AND pending=1", (workspace, task)
    )


def drain_cleanup(store, workspace: str):
    """Retry post-commit removals, including files held open during an earlier attempt."""
    with store.connect() as conn:
        pending = conn.execute(
            "SELECT kind,target FROM pending_cleanup WHERE workspace=?", (workspace,)
        ).fetchall()
    for kind, target in pending:
        try:
            if kind == "checkpoint":
                db = store.root / "checkpoints.sqlite"
                if db.is_file():
                    with closing(sqlite3.connect(db, timeout=20)) as checkpoints:
                        SqliteSaver(checkpoints).delete_thread(target)
                        tables = {
                            r[0]
                            for r in checkpoints.execute(
                                "SELECT name FROM sqlite_master WHERE type='table'"
                            )
                        }
                        if "folio_turns" in tables:
                            saved_tasks = [
                                r[0]
                                for r in checkpoints.execute(
                                    "SELECT task FROM folio_turns WHERE workspace=? AND thread=?",
                                    (workspace, target),
                                ).fetchall()
                            ]
                            for saved in ("folio_saved_checkpoints", "folio_saved_writes"):
                                if saved in tables:
                                    for saved_task in saved_tasks:
                                        checkpoints.execute(
                                            f"DELETE FROM {saved} WHERE recovery_task=?",
                                            (saved_task,),
                                        )
                            checkpoints.execute(
                                "DELETE FROM folio_turns WHERE workspace=? AND thread=?",
                                (workspace, target),
                            )
                            checkpoints.commit()
            else:
                output = Path(target)
                if output.parent.resolve() == store.root / workspace / "outputs":
                    output.unlink(missing_ok=True)
        except (OSError, sqlite3.Error) as exc:
            logger.warning("Cleanup deferred kind=%s error_type=%s", kind, type(exc).__name__)
            continue
        with store.connect() as conn:
            conn.execute(
                "DELETE FROM pending_cleanup WHERE workspace=? AND kind=? AND target=?",
                (workspace, kind, target),
            )


def recover_document_imports(store):
    """Run at startup under the exclusive data-directory lock to clean uncommitted uploads."""
    with store.connect() as conn:
        registered = {Path(row[0]).resolve() for row in conn.execute("SELECT path FROM documents")}
        pending = [dict(row) for row in conn.execute("SELECT * FROM pending_document_imports")]
    candidates = {(row["workspace"], Path(row["path"])) for row in pending}
    for workspace in store.workspaces():
        directory = store.root / workspace["id"] / "documents"
        if directory.is_dir() and not directory.is_symlink():
            candidates.update(
                (workspace["id"], path)
                for path in directory.iterdir()
                if _MANAGED_DOCUMENT.fullmatch(path.name)
                and path.is_file()
                and not path.is_symlink()
            )
    for workspace, path in candidates:
        directory = store.root / workspace / "documents"
        if path.parent.resolve() != directory or not _MANAGED_DOCUMENT.fullmatch(path.name):
            continue
        if path.resolve() in registered:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Upload recovery deferred error_type=%s", type(exc).__name__)
    with store.connect() as conn:
        for row in pending:
            path = Path(row["path"])
            if not path.exists() or path.resolve() in registered:
                conn.execute(
                    "DELETE FROM pending_document_imports WHERE workspace=? AND document_id=?",
                    (row["workspace"], row["document_id"]),
                )
