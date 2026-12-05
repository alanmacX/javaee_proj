"""Reconcile pre-transactional releases without deleting published ledger entries."""

import json
import logging
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

logger = logging.getLogger(__name__)
_MANAGED_DOCUMENT = re.compile(r"[0-9a-f]{32}\.(?:docx|xlsx|md|txt|pdf)")


def recover_document_imports(store):
    """Run only at startup under the exclusive data-directory lock, before accepting uploads."""
    with store.connect() as conn:
        registered = {Path(row[0]).resolve() for row in conn.execute("SELECT path FROM documents")}
        pending = [dict(row) for row in conn.execute("SELECT * FROM pending_document_imports")]
    candidates = {(row["workspace"], Path(row["path"])) for row in pending}
    for workspace in store.workspaces():
        directory = store.root / workspace["id"] / "documents"
        if directory.is_dir() and not directory.is_symlink():
            candidates.update(
                (workspace["id"], path) for path in directory.iterdir()
                if _MANAGED_DOCUMENT.fullmatch(path.name) and path.is_file()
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
            continue
        with store.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO migration_review(workspace,kind,target,action) "
                "VALUES (?,'upload',?,'removed_uncommitted_upload')", (workspace, path.name),
            )
    with store.connect() as conn:
        for row in pending:
            path = Path(row["path"])
            if not path.exists() or path.resolve() in registered:
                conn.execute(
                    "DELETE FROM pending_document_imports WHERE workspace=? AND document_id=?",
                    (row["workspace"], row["document_id"]),
                )


def reconcile_legacy_data(store):
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO migration_review(workspace,kind,target,action) "
            "SELECT e.workspace,'extraction',e.id,'review_published_failed_task' "
            "FROM extractions e JOIN tasks t ON t.workspace=e.workspace AND t.id=e.task_id "
            "WHERE e.pending=0 AND t.status IN ('failed','cancelled','interrupted')"
        )
        orphaned = conn.execute(
            "SELECT a.workspace,a.id,a.path FROM artifacts a WHERE NOT EXISTS "
            "(SELECT 1 FROM tasks t WHERE t.workspace=a.workspace AND t.id=a.task)"
        ).fetchall()
        for row in orphaned:
            conn.execute(
                "INSERT OR IGNORE INTO migration_review(workspace,kind,target,action) "
                "VALUES (?,'artifact',?,'queued_orphan_cleanup')", (row["workspace"], row["id"])
            )
            conn.execute(
                "INSERT OR IGNORE INTO pending_cleanup VALUES (?,'output',?)",
                (row["workspace"], row["path"]),
            )
            conn.execute(
                "DELETE FROM artifacts WHERE workspace=? AND id=?", (row["workspace"], row["id"])
            )
        owners = {row[0] for row in conn.execute(
            "SELECT id FROM conversations UNION SELECT id FROM tasks"
        )}
    _remove_ownerless_checkpoints(store, owners)
    with store.connect() as conn:
        review = [dict(row) for row in conn.execute(
            "SELECT workspace,kind,target,action,created_at FROM migration_review "
            "ORDER BY workspace,kind,target"
        )]
    if review:
        # IDs and migration actions only; the ledger itself remains in SQLite for review.
        report = store.root / "migration-review.json"
        temporary = report.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(report)


def _remove_ownerless_checkpoints(store, owners):
    database = store.root / "checkpoints.sqlite"
    if not database.is_file():
        return
    with closing(sqlite3.connect(database, timeout=20)) as checkpoints:
        tables = {row[0] for row in checkpoints.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        threads = set()
        for table in ("checkpoints", "writes"):
            if table in tables:
                threads.update(row[0] for row in checkpoints.execute(
                    f"SELECT DISTINCT thread_id FROM {table}"
                ))
        for thread in threads - owners:
            try:
                SqliteSaver(checkpoints).delete_thread(thread)
            except sqlite3.Error as exc:
                logger.warning(
                    "Legacy checkpoint cleanup deferred error_type=%s", type(exc).__name__
                )
                action = "deferred_orphan_cleanup"
            else:
                action = "removed_orphan_checkpoint"
            with store.connect() as conn:
                # Deleted legacy conversations did not retain workspace ownership. These entries
                # are available only in the local manifest, never in a workspace-scoped API.
                conn.execute(
                    "INSERT INTO migration_review(workspace,kind,target,action) "
                    "VALUES ('','checkpoint',?,?) ON CONFLICT(workspace,kind,target) "
                    "DO UPDATE SET action=excluded.action", (thread, action),
                )
