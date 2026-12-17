import sqlite3
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

INDEXES = (
    "CREATE INDEX IF NOT EXISTS documents_by_workspace ON documents(workspace) "
    "WHERE role!='archived'",
    "CREATE INDEX IF NOT EXISTS conversations_by_workspace_updated "
    "ON conversations(workspace,updated_at)",
    "CREATE INDEX IF NOT EXISTS conversations_by_template "
    "ON conversations(workspace,template_id) WHERE template_id IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS conversations_by_origin "
    "ON conversations(workspace,origin_task_id) WHERE origin_task_id IS NOT NULL",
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
    "CREATE INDEX IF NOT EXISTS active_classifications ON classifications(workspace) "
    "WHERE status IN ('queued','running')",
    "CREATE INDEX IF NOT EXISTS annotations_by_target "
    "ON annotations(workspace,target_kind,target_id,created_at)",
)


class Database:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "folio.sqlite"
        self._blocks_cache: OrderedDict[tuple[str, str], dict] = OrderedDict()
        self._blocks_cache_lock = Lock()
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
                    duration_ms INTEGER,
                    base_artifact_id TEXT,
                    allow_memory INTEGER NOT NULL DEFAULT 0,
                    supplementary_document_ids TEXT NOT NULL DEFAULT '[]',
                    annotation_ids TEXT NOT NULL DEFAULT '[]',
                    thinking_mode TEXT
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
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    origin_task_id TEXT
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, label TEXT NOT NULL,
                    value TEXT NOT NULL, category TEXT NOT NULL DEFAULT '',
                    document_id TEXT NOT NULL,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(workspace,label)
                );
                CREATE TABLE IF NOT EXISTS search_blocks (
                    id INTEGER PRIMARY KEY, document_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL, address TEXT NOT NULL, text TEXT NOT NULL,
                    search_text TEXT NOT NULL DEFAULT ''
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
                    scope, tokens, content='', tokenize='trigram case_sensitive 1'
                );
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
                    source_task_id TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS pending_cleanup (
                    workspace TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
                    PRIMARY KEY (workspace,kind,target)
                );
                CREATE TABLE IF NOT EXISTS pending_task_completions (
                    workspace TEXT NOT NULL, task TEXT NOT NULL,
                    status TEXT NOT NULL, result TEXT, error TEXT, duration_ms INTEGER,
                    recovery_attempted INTEGER NOT NULL DEFAULT 0,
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
                CREATE TABLE IF NOT EXISTS classifications (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    items TEXT NOT NULL DEFAULT '[]',
                    document_ids TEXT NOT NULL DEFAULT '[]',
                    error TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS annotations (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    target_kind TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    address TEXT NOT NULL,
                    page INTEGER,
                    bbox TEXT NOT NULL DEFAULT '',
                    quote TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '用户',
                    color TEXT NOT NULL DEFAULT 'amber',
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            task_cols = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
            if "thinking_mode" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN thinking_mode TEXT")
            if "annotation_ids" not in task_cols:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN annotation_ids TEXT NOT NULL DEFAULT '[]'"
                )
            ann_cols = {row[1] for row in conn.execute("PRAGMA table_info(annotations)")}
            if "page" not in ann_cols:
                conn.execute("ALTER TABLE annotations ADD COLUMN page INTEGER")
            if "bbox" not in ann_cols:
                conn.execute(
                    "ALTER TABLE annotations ADD COLUMN bbox TEXT NOT NULL DEFAULT ''"
                )
            if "category" not in {row[1] for row in conn.execute("PRAGMA table_info(memories)")}:
                conn.execute("ALTER TABLE memories ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            if "document_ids" not in {
                row[1] for row in conn.execute("PRAGMA table_info(classifications)")
            }:
                conn.execute(
                    "ALTER TABLE classifications ADD COLUMN document_ids TEXT NOT NULL DEFAULT '[]'"
                )
            for statement in INDEXES:
                conn.execute(statement)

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
