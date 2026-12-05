import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from folio.storage.library import index_source

INDEXES = (
    "CREATE INDEX IF NOT EXISTS documents_by_workspace ON documents(workspace) "
    "WHERE role!='archived'",
    "CREATE INDEX IF NOT EXISTS conversations_by_workspace_updated "
    "ON conversations(workspace,updated_at)",
    "CREATE INDEX IF NOT EXISTS conversations_by_template "
    "ON conversations(workspace,template_id) WHERE template_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS tasks_by_conversation ON tasks(workspace,conversation_id)",
    "CREATE INDEX IF NOT EXISTS active_tasks_by_workspace_conversation "
    "ON tasks(workspace,conversation_id) WHERE status IN ('queued','running')",
    "CREATE INDEX IF NOT EXISTS artifacts_by_workspace ON artifacts(workspace)",
    "CREATE INDEX IF NOT EXISTS artifacts_by_task ON artifacts(task,workspace)",
    "CREATE INDEX IF NOT EXISTS artifact_continuations "
    "ON artifacts(task,workspace,json_extract(report,'$.base_artifact_id')) "
    "WHERE json_extract(report,'$.base_artifact_id') IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS artifacts_by_base ON artifacts("
    "workspace,json_extract(report,'$.base_artifact_id')) "
    "WHERE json_extract(report,'$.base_artifact_id') IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS extractions_by_workspace ON extractions(workspace)",
    "CREATE INDEX IF NOT EXISTS pending_extractions_by_task "
    "ON extractions(workspace,task_id,artifact_id) WHERE pending=1",
    "CREATE INDEX IF NOT EXISTS memories_by_document ON memories(workspace,document_id)",
)


class Database:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "folio.sqlite"
        with self.connect() as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS workspaces (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, name TEXT NOT NULL,
                    role TEXT NOT NULL, path TEXT NOT NULL, blocks TEXT NOT NULL,
                    doc_type TEXT NOT NULL DEFAULT '',
                    data_types TEXT NOT NULL DEFAULT '[]',
                    summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, request TEXT NOT NULL,
                    template_id TEXT, status TEXT NOT NULL DEFAULT 'queued',
                    result TEXT, error TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    conversation_id TEXT,
                    duration_ms INTEGER
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT NOT NULL,
                    kind TEXT NOT NULL, payload TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS task_events ON events(task,seq);
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, task TEXT NOT NULL,
                    name TEXT NOT NULL, path TEXT NOT NULL, report TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, title TEXT NOT NULL,
                    template_id TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    title_generated INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, label TEXT NOT NULL,
                    value TEXT NOT NULL, document_id TEXT NOT NULL,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(workspace,label)
                );
                CREATE TABLE IF NOT EXISTS search_blocks (
                    id INTEGER PRIMARY KEY, document_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL, address TEXT NOT NULL, text TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
                    scope, tokens, content='', tokenize='trigram case_sensitive 1'
                );
                CREATE TABLE IF NOT EXISTS search_migrations (version INTEGER PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS extractions (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    artifact_id TEXT NOT NULL,
                    record_group TEXT NOT NULL DEFAULT '',
                    field_name TEXT NOT NULL,
                    field_value TEXT NOT NULL,
                    data_type TEXT NOT NULL DEFAULT 'text',
                    document_id TEXT NOT NULL,
                    document_name TEXT NOT NULL,
                    address TEXT NOT NULL,
                    quote TEXT NOT NULL,
                    pending INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS pending_cleanup (
                    workspace TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
                    PRIMARY KEY (workspace,kind,target)
                );
                CREATE TABLE IF NOT EXISTS pending_task_completions (
                    workspace TEXT NOT NULL, task TEXT NOT NULL,
                    status TEXT NOT NULL, result TEXT, error TEXT, duration_ms INTEGER,
                    PRIMARY KEY (workspace,task)
                );
                CREATE TABLE IF NOT EXISTS document_operations (
                    workspace TEXT NOT NULL, operation_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, document_id TEXT NOT NULL,
                    response TEXT NOT NULL,
                    PRIMARY KEY (workspace,operation_id)
                );
                CREATE TABLE IF NOT EXISTS task_operations (
                    workspace TEXT NOT NULL, operation_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, task_id TEXT NOT NULL,
                    PRIMARY KEY (workspace,operation_id)
                );
                CREATE TABLE IF NOT EXISTS pending_document_imports (
                    workspace TEXT NOT NULL, document_id TEXT NOT NULL, path TEXT NOT NULL,
                    PRIMARY KEY (workspace,document_id)
                );
                CREATE TABLE IF NOT EXISTS migration_review (
                    workspace TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
                    action TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (workspace,kind,target)
                );
                CREATE TABLE IF NOT EXISTS classifications (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    items TEXT NOT NULL DEFAULT '[]',
                    document_ids TEXT NOT NULL DEFAULT '[]',
                    error TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            conn.execute("BEGIN IMMEDIATE")
            task_cols = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
            recovery_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(pending_task_completions)")
            }
            if "recovery_attempted" not in recovery_cols:
                conn.execute(
                    "ALTER TABLE pending_task_completions ADD COLUMN "
                    "recovery_attempted INTEGER NOT NULL DEFAULT 0"
                )
            if "conversation_id" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN conversation_id TEXT")
            if "duration_ms" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN duration_ms INTEGER")
            if "base_artifact_id" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN base_artifact_id TEXT")
            if "allow_memory" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN allow_memory INTEGER NOT NULL DEFAULT 0")
            if "supplementary_document_ids" not in task_cols:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN supplementary_document_ids "
                    "TEXT NOT NULL DEFAULT '[]'"
                )

            conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}
            if "title_generated" not in conv_cols:
                conn.execute(
                    "ALTER TABLE conversations ADD COLUMN title_generated "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            if "origin_task_id" not in conv_cols:
                conn.execute("ALTER TABLE conversations ADD COLUMN origin_task_id TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS conversations_by_origin "
                "ON conversations(workspace,origin_task_id) WHERE origin_task_id IS NOT NULL"
            )

            extraction_cols = {r[1] for r in conn.execute("PRAGMA table_info(extractions)")}
            if "source_task_id" not in extraction_cols:
                conn.execute("ALTER TABLE extractions ADD COLUMN source_task_id TEXT")
            if "pending" not in extraction_cols:
                conn.execute(
                    "ALTER TABLE extractions ADD COLUMN pending INTEGER NOT NULL DEFAULT 0"
                )
                conn.execute(
                    "UPDATE extractions SET pending=1 WHERE EXISTS "
                    "(SELECT 1 FROM tasks t WHERE t.workspace=extractions.workspace "
                    "AND t.id=extractions.task_id AND t.status IN ('queued','running'))"
                )

            classification_cols = {r[1] for r in conn.execute("PRAGMA table_info(classifications)")}
            if "document_ids" not in classification_cols:
                conn.execute(
                    "ALTER TABLE classifications ADD COLUMN document_ids TEXT NOT NULL DEFAULT '[]'"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS active_classifications ON classifications(workspace) "
                "WHERE status IN ('queued','running')"
            )

            doc_cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
            if "doc_type" not in doc_cols:
                conn.execute("ALTER TABLE documents ADD COLUMN doc_type TEXT NOT NULL DEFAULT ''")
            if "data_types" not in doc_cols:
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN data_types TEXT NOT NULL DEFAULT '[]'"
                )
            if "summary" not in doc_cols:
                conn.execute("ALTER TABLE documents ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
            if "created_at" not in doc_cols:
                conn.execute("ALTER TABLE documents ADD COLUMN created_at TEXT")
            if "display_version" not in doc_cols:
                conn.execute("ALTER TABLE documents ADD COLUMN display_version INTEGER DEFAULT 0")
            search_cols = {r[1] for r in conn.execute("PRAGMA table_info(search_blocks)")}
            if "search_text" not in search_cols:
                conn.execute("ALTER TABLE search_blocks ADD COLUMN search_text TEXT DEFAULT ''")

            for statement in INDEXES:
                conn.execute(statement)

            unclassified = conn.execute(
                "SELECT id, name, role, blocks FROM documents "
                "WHERE doc_type='' AND role!='archived'"
            ).fetchall()
            if unclassified:
                from folio.documents.metadata import structural_metadata

                for row in unclassified:
                    meta = structural_metadata(row["name"], row["role"], json.loads(row["blocks"]))
                    conn.execute(
                        "UPDATE documents SET doc_type=?, data_types=?, summary=? WHERE id=?",
                        (
                            meta["doc_type"],
                            json.dumps(meta["data_types"], ensure_ascii=False),
                            meta["summary"],
                            row["id"],
                        ),
                    )
            if not conn.execute("SELECT 1 FROM search_migrations WHERE version=1").fetchone():
                for row in conn.execute(
                    "SELECT id,workspace,blocks FROM documents WHERE role='source'"
                ):
                    index_source(conn, row["workspace"], row["id"], json.loads(row["blocks"]))
                conn.execute("INSERT INTO search_migrations VALUES (1)")

        from folio.storage.migrations import reconcile_legacy_data
        from folio.storage.xlsx_metadata import migrate_xlsx_display

        migrate_xlsx_display(self)
        reconcile_legacy_data(self)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            conn.create_function("casefold", 1, str.casefold, deterministic=True)
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
