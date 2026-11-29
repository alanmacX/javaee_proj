import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


def uid() -> str:
    return uuid4().hex


class Store:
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
                CREATE TABLE IF NOT EXISTS artifacts (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, task TEXT NOT NULL,
                    name TEXT NOT NULL, path TEXT NOT NULL, report TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, title TEXT NOT NULL,
                    template_id TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, label TEXT NOT NULL,
                    value TEXT NOT NULL, document_id TEXT NOT NULL,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(workspace,label)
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
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS classifications (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    items TEXT NOT NULL DEFAULT '[]',
                    error TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            task_cols = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "conversation_id" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN conversation_id TEXT")
            if "duration_ms" not in task_cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN duration_ms INTEGER")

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

            unclassified = conn.execute(
                "SELECT id, name, role, blocks FROM documents "
                "WHERE doc_type='' AND role!='archived'"
            ).fetchall()
            if unclassified:
                from folio.documents import classify_document

                for row in unclassified:
                    meta = classify_document(row["name"], row["role"], json.loads(row["blocks"]))
                    conn.execute(
                        "UPDATE documents SET doc_type=?, data_types=?, summary=? WHERE id=?",
                        (
                            meta["doc_type"],
                            json.dumps(meta["data_types"], ensure_ascii=False),
                            meta["summary"],
                            row["id"],
                        ),
                    )

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=20)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def workspace(self, workspace: str):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM workspaces WHERE id=?", (workspace,)).fetchone()
        if row is None:
            raise KeyError("未找到该工作区")
        return dict(row)

    def create_workspace(self, name: str):
        item = {"id": uid(), "name": name}
        with self.connect() as conn:
            conn.execute("INSERT INTO workspaces VALUES (:id, :name)", item)
        return item

    def workspaces(self):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM workspaces ORDER BY rowid")]

    def conversations(self, workspace: str):
        self.workspace(workspace)
        with self.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM conversations WHERE workspace=? "
                    "ORDER BY updated_at DESC,rowid DESC",
                    (workspace,),
                )
            ]

    def conversation(self, workspace: str, conversation: str):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE workspace=? AND id=?", (workspace, conversation)
            ).fetchone()
        if row is None:
            raise KeyError("未找到该对话")
        return dict(row)

    def create_conversation(self, workspace: str, title: str):
        self.workspace(workspace)
        conversation = uid()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO conversations (id,workspace,title) VALUES (?,?,?)",
                (conversation, workspace, title),
            )
        return self.conversation(workspace, conversation)

    def delete_conversation(self, workspace: str, conversation: str):
        self.conversation(workspace, conversation)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active = conn.execute(
                "SELECT 1 FROM tasks WHERE workspace=? AND conversation_id=? "
                "AND status IN ('queued','running')",
                (workspace, conversation),
            ).fetchone()
            if active:
                raise ConversationBusy("当前对话有任务正在执行，请稍后再删除")
            task_ids = [
                r[0]
                for r in conn.execute(
                    "SELECT id FROM tasks WHERE workspace=? AND conversation_id=?",
                    (workspace, conversation),
                ).fetchall()
            ]
            for task_id in task_ids:
                conn.execute("DELETE FROM events WHERE task=?", (task_id,))
            conn.execute(
                "DELETE FROM tasks WHERE workspace=? AND conversation_id=?",
                (workspace, conversation),
            )
            conn.execute(
                "DELETE FROM conversations WHERE workspace=? AND id=?",
                (workspace, conversation),
            )

    def conversation_tasks(self, workspace: str, conversation: str):
        self.conversation(workspace, conversation)
        with self.connect() as conn:
            ids = [
                r[0]
                for r in conn.execute(
                    "SELECT id FROM tasks WHERE workspace=? AND conversation_id=? ORDER BY rowid",
                    (workspace, conversation),
                )
            ]
        return [self.task(workspace, task) for task in ids]

    def memories(self, workspace: str):
        self.workspace(workspace)
        with self.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM memories WHERE workspace=? ORDER BY rowid", (workspace,)
                )
            ]

    def remember(self, workspace: str, label: str, value: str):
        doc = self.add_document(
            workspace, f"{label}.md", "source", f"{label}：{value}".encode("utf-8")
        )
        try:
            with self.connect() as conn:
                old = conn.execute(
                    "SELECT * FROM memories WHERE workspace=? AND label=?", (workspace, label)
                ).fetchone()
                memory = old["id"] if old else uid()
                if old:
                    conn.execute(
                        "UPDATE documents SET role='archived' WHERE id=?", (old["document_id"],)
                    )
                conn.execute(
                    "INSERT INTO memories (id,workspace,label,value,document_id) "
                    "VALUES (?,?,?,?,?) "
                    "ON CONFLICT(workspace,label) DO UPDATE SET value=excluded.value, "
                    "document_id=excluded.document_id,updated_at=CURRENT_TIMESTAMP",
                    (memory, workspace, label, value, doc["id"]),
                )
        except BaseException:
            with self.connect() as conn:
                conn.execute("UPDATE documents SET role='archived' WHERE id=?", (doc["id"],))
            raise
        return {"id": memory, "label": label, "value": value, "document_id": doc["id"]}

    def delete_memory(self, workspace: str, memory_id: str):
        self.workspace(workspace)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM memories WHERE workspace=? AND id=?", (workspace, memory_id)
            ).fetchone()
            if row is None:
                raise KeyError("未找到该常用信息")
            conn.execute("UPDATE documents SET role='archived' WHERE id=?", (row["document_id"],))
            conn.execute("DELETE FROM memories WHERE workspace=? AND id=?", (workspace, memory_id))

    def documents(self, workspace: str):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,name,role,doc_type,data_types,summary FROM documents "
                "WHERE workspace=? AND role!='archived' ORDER BY rowid",
                (workspace,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["data_types"] = json.loads(item["data_types"] or "[]")
            except json.JSONDecodeError:
                item["data_types"] = []
            result.append(item)
        return result

    def document(self, workspace: str, document: str):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE workspace=? AND id=?", (workspace, document)
            ).fetchone()
        if row is None:
            raise KeyError("未找到该文档")
        item = dict(row)
        item["blocks"] = json.loads(item["blocks"])
        try:
            item["data_types"] = json.loads(item.get("data_types") or "[]")
        except json.JSONDecodeError:
            item["data_types"] = []
        return item

    def add_document(self, workspace: str, name: str, role: str, content: bytes):
        from folio.documents import classify_document, parse

        self.workspace(workspace)
        document = uid()
        directory = self.root / workspace / "documents"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (document + Path(name).suffix.lower())
        path.write_bytes(content)
        try:
            blocks = parse(path)
            meta = classify_document(name, role, blocks)
            with self.connect() as conn:
                conn.execute(
                    "INSERT INTO documents "
                    "(id,workspace,name,role,path,blocks,doc_type,data_types,summary) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        document,
                        workspace,
                        name,
                        role,
                        str(path),
                        json.dumps(blocks, ensure_ascii=False),
                        meta["doc_type"],
                        json.dumps(meta["data_types"], ensure_ascii=False),
                        meta["summary"],
                    ),
                )
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {
            "id": document,
            "name": name,
            "role": role,
            "block_count": len(blocks),
            "doc_type": meta["doc_type"],
            "data_types": meta["data_types"],
            "summary": meta["summary"],
        }

    def update_document_classification(
        self,
        workspace: str,
        document_id: str,
        doc_type: str,
        data_types: list[str],
        summary: str,
    ):
        self.document(workspace, document_id)
        with self.connect() as conn:
            conn.execute(
                "UPDATE documents SET doc_type=?, data_types=?, summary=? "
                "WHERE workspace=? AND id=?",
                (
                    doc_type,
                    json.dumps(data_types, ensure_ascii=False),
                    summary,
                    workspace,
                    document_id,
                ),
            )

    def delete_document(self, workspace: str, document_id: str):
        doc = self.document(workspace, document_id)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            active = conn.execute(
                "SELECT 1 FROM tasks WHERE workspace=? AND status IN ('queued','running')",
                (workspace,),
            ).fetchone()
            if active:
                raise ConversationBusy("当前有任务正在执行，请等待完成后再删除资料")
            mem = conn.execute(
                "SELECT id FROM memories WHERE workspace=? AND document_id=?",
                (workspace, document_id),
            ).fetchone()
            if mem:
                conn.execute("DELETE FROM memories WHERE id=?", (mem["id"],))
            conn.execute(
                "UPDATE conversations SET template_id=NULL WHERE workspace=? AND template_id=?",
                (workspace, document_id),
            )
            # Archive if cited by existing artifacts/extractions, otherwise delete cleanly
            cited = conn.execute(
                "SELECT 1 FROM extractions WHERE workspace=? AND document_id=?",
                (workspace, document_id),
            ).fetchone()
            if cited:
                conn.execute(
                    "UPDATE documents SET role='archived' WHERE workspace=? AND id=?",
                    (workspace, document_id),
                )
            else:
                conn.execute(
                    "DELETE FROM documents WHERE workspace=? AND id=?",
                    (workspace, document_id),
                )
                Path(doc["path"]).unlink(missing_ok=True)

    def save_extractions(
        self, workspace: str, task_id: str, artifact_id: str, records: list[dict]
    ) -> list[dict]:
        self.workspace(workspace)
        saved = []
        with self.connect() as conn:
            for item in records:
                rec_id = uid()
                row = {
                    "id": rec_id,
                    "workspace": workspace,
                    "task_id": task_id,
                    "artifact_id": artifact_id,
                    "record_group": item.get("record_group", ""),
                    "field_name": item["field_name"],
                    "field_value": str(item["field_value"]),
                    "data_type": item.get("data_type", "text"),
                    "document_id": item["document_id"],
                    "document_name": item["document_name"],
                    "address": item["address"],
                    "quote": item["quote"],
                }
                conn.execute(
                    "INSERT INTO extractions "
                    "(id,workspace,task_id,artifact_id,record_group,field_name,field_value,"
                    "data_type,document_id,document_name,address,quote) "
                    "VALUES (:id,:workspace,:task_id,:artifact_id,:record_group,:field_name,"
                    ":field_value,:data_type,:document_id,:document_name,:address,:quote)",
                    row,
                )
                saved.append(row)
        return saved

    def extractions(self, workspace: str) -> list[dict]:
        self.workspace(workspace)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM extractions WHERE workspace=? ORDER BY rowid DESC",
                (workspace,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_extraction(self, workspace: str, extraction_id: str):
        self.workspace(workspace)
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM extractions WHERE workspace=? AND id=?",
                (workspace, extraction_id),
            )
            if cur.rowcount == 0:
                raise KeyError("未找到该提取记录")

    def create_classification(self, workspace: str) -> dict:
        self.workspace(workspace)
        job_id = uid()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO classifications (id, workspace, status) VALUES (?, ?, 'queued')",
                (job_id, workspace),
            )
        return self.classification(workspace, job_id)

    def set_classification(
        self, job_id: str, status: str, items: list[dict] | None = None, error: str | None = None
    ):
        with self.connect() as conn:
            conn.execute(
                "UPDATE classifications SET status=?, items=?, error=? WHERE id=?",
                (
                    status,
                    json.dumps(items or [], ensure_ascii=False),
                    error,
                    job_id,
                ),
            )

    def classification(self, workspace: str, job_id: str) -> dict:
        self.workspace(workspace)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM classifications WHERE workspace=? AND id=?",
                (workspace, job_id),
            ).fetchone()
        if row is None:
            raise KeyError("未找到该分类识别任务")
        item = dict(row)
        item["items"] = json.loads(item["items"] or "[]")
        return item

    def create_task(
        self,
        workspace: str,
        request: str,
        template: str | None,
        conversation: str | None = None,
        clear_template: bool = False,
    ):
        self.workspace(workspace)
        if conversation:
            session = self.conversation(workspace, conversation)
            template = None if clear_template else template or session["template_id"]
        if template:
            doc = self.document(workspace, template)
            if doc["role"] != "template":
                raise ValueError("所选文件不是有效的待填表格")
        task = uid()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conversation:
                active = conn.execute(
                    "SELECT id FROM tasks WHERE conversation_id=? "
                    "AND status IN ('queued','running')",
                    (conversation,),
                ).fetchone()
                if active:
                    raise ConversationBusy("请等待当前回复生成完毕")
                conn.execute(
                    "UPDATE conversations SET title=CASE WHEN title IN ('新对话','新建对话') "
                    "THEN ? ELSE title END, "
                    "template_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (request[:32], template, conversation),
                )
            conn.execute(
                "INSERT INTO tasks (id,workspace,request,template_id,conversation_id) "
                "VALUES (?,?,?,?,?)",
                (task, workspace, request, template, conversation),
            )
        return self.task(workspace, task)

    def task(self, workspace: str, task: str):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE workspace=? AND id=?", (workspace, task)
            ).fetchone()
        if row is None:
            raise KeyError("未找到该任务")
        item = dict(row)
        item["result"] = json.loads(item["result"]) if item["result"] else None
        return item

    def set_task(
        self, task: str, status: str, result=None, error=None, duration_ms: int | None = None
    ):
        with self.connect() as conn:
            if duration_ms is not None:
                conn.execute(
                    "UPDATE tasks SET status=?,result=?,error=?,duration_ms=? WHERE id=?",
                    (
                        status,
                        json.dumps(result, ensure_ascii=False) if result is not None else None,
                        error,
                        duration_ms,
                        task,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE tasks SET status=?,result=?,error=? WHERE id=?",
                    (
                        status,
                        json.dumps(result, ensure_ascii=False) if result is not None else None,
                        error,
                        task,
                    ),
                )

    def event(self, task: str, kind: str, payload):
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO events (task,kind,payload) VALUES (?,?,?)",
                (
                    task,
                    kind,
                    json.dumps(payload, ensure_ascii=False, default=str),
                ),
            )

    def events(self, task: str, after: int = 0):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events WHERE task=? AND seq>? ORDER BY seq LIMIT 200",
                (task, after),
            ).fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def artifacts(self, workspace: str, task: str):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,name,report FROM artifacts WHERE workspace=? AND task=?",
                (workspace, task),
            ).fetchall()
        return [{**dict(r), "report": json.loads(r["report"])} for r in rows]

    def artifact(self, workspace: str, artifact: str):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE workspace=? AND id=?", (workspace, artifact)
            ).fetchone()
        if row is None:
            raise KeyError("未找到生成的文件")
        return dict(row)


class ConversationBusy(ValueError):
    pass
