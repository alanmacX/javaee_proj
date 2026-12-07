import json

from folio.errors import ConversationBusy, NotFoundError
from folio.storage.cleanup import discard_task_artifacts, drain_cleanup
from folio.storage.common import title_preview, uid

_CONVERSATION_FIELDS = "id,workspace,title,template_id,created_at,updated_at,origin_task_id"


class ConversationRecords:
    def conversations(self, workspace: str):
        self.workspace(workspace)
        with self.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    f"SELECT {_CONVERSATION_FIELDS} FROM conversations WHERE workspace=? "
                    "ORDER BY updated_at DESC,rowid DESC",
                    (workspace,),
                )
            ]

    def search_conversations(self, workspace: str, query: str, limit: int):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,title,template_id FROM conversations "
                "WHERE workspace=? AND instr(casefold(title),?)>0 "
                "ORDER BY updated_at DESC,rowid DESC LIMIT ?",
                (workspace, query, limit),
            )
            return [dict(row) for row in rows]

    def conversation(self, workspace: str, conversation: str):
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {_CONVERSATION_FIELDS} FROM conversations WHERE workspace=? AND id=?",
                (workspace, conversation),
            ).fetchone()
        if row is None:
            raise NotFoundError("未找到该对话")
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

    def conversation_for_artifact(self, workspace: str, artifact_id: str):
        """Resolve an owner or derive a conversation from a final, usable output."""
        self.workspace(workspace)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = conn.execute(
                "SELECT t.id,t.conversation_id,t.status,t.request,d.id AS template_id "
                "FROM artifacts a JOIN tasks t ON t.workspace=a.workspace AND t.id=a.task "
                "LEFT JOIN documents d ON d.workspace=t.workspace AND d.id=t.template_id "
                "AND d.role='template' WHERE a.workspace=? AND a.id=?",
                (workspace, artifact_id),
            ).fetchone()
            if source is None:
                raise NotFoundError("未找到所选生成文件")
            if source["status"] not in {"completed", "failed", "cancelled", "interrupted"}:
                raise ConversationBusy("生成文件所属任务仍在执行或待恢复，请先完成任务恢复")
            conversation = source["conversation_id"]
            if not conversation:
                existing = conn.execute(
                    "SELECT id FROM conversations WHERE workspace=? AND origin_task_id=?",
                    (workspace, source["id"]),
                ).fetchone()
                if existing:
                    conversation = existing["id"]
                else:
                    conversation = uid()
                    conn.execute(
                        "INSERT INTO conversations "
                        "(id,workspace,title,template_id,origin_task_id) VALUES (?,?,?,?,?)",
                        (conversation, workspace, title_preview(source["request"]),
                         source["template_id"], source["id"]),
                    )
        return self.conversation(workspace, conversation)

    def delete_conversation(self, workspace: str, conversation: str):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute(
                "SELECT 1 FROM conversations WHERE workspace=? AND id=?", (workspace, conversation)
            ).fetchone():
                raise NotFoundError("未找到该对话")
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
                discard_task_artifacts(conn, workspace, task_id)
                conn.execute("DELETE FROM events WHERE task=?", (task_id,))
                conn.execute(
                    "DELETE FROM pending_task_completions WHERE workspace=? AND task=?",
                    (workspace, task_id),
                )
                conn.execute(
                    "DELETE FROM task_operations WHERE workspace=? AND task_id=?",
                    (workspace, task_id),
                )
            conn.execute(
                "INSERT OR IGNORE INTO pending_cleanup VALUES (?,'checkpoint',?)",
                (workspace, conversation),
            )
            conn.execute(
                "DELETE FROM tasks WHERE workspace=? AND conversation_id=?",
                (workspace, conversation),
            )
            conn.execute(
                "DELETE FROM conversations WHERE workspace=? AND id=?",
                (workspace, conversation),
            )
        drain_cleanup(self, workspace)

    def conversation_tasks(self, workspace: str, conversation: str, limit: int, before: str | None):
        criteria = "workspace=? AND conversation_id=?"
        params = [workspace, conversation]
        with self.connect() as conn:
            if before:
                cursor = conn.execute(
                    "SELECT rowid FROM tasks WHERE workspace=? AND conversation_id=? AND id=?",
                    (*params, before),
                ).fetchone()
                if cursor is None:
                    raise NotFoundError("未找到该对话的历史位置")
                criteria += " AND rowid<?"
                params.append(cursor[0])
            rows = conn.execute(
                "SELECT id,workspace,conversation_id,request,status,template_id,created_at,"
                "duration_ms,error,json_remove(result,'$.artifacts') AS result FROM tasks "
                f"WHERE {criteria} ORDER BY rowid DESC LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        tasks = [
            {**dict(row), "result": json.loads(row["result"]) if row["result"] else None}
            for row in reversed(rows[:limit])
        ]
        return tasks, tasks[0]["id"] if len(rows) > limit else None

    def title_request(self, workspace: str, conversation: str):
        session = self.conversation(workspace, conversation)
        with self.connect() as conn:
            first = conn.execute(
                "SELECT t.request FROM tasks t JOIN conversations c "
                "ON t.workspace=c.workspace AND t.conversation_id=c.id "
                "WHERE c.workspace=? AND c.id=? AND c.title_generated=0 ORDER BY t.rowid LIMIT 1",
                (workspace, conversation),
            ).fetchone()
        if not first:
            return session, None
        request = first["request"]
        return session, request if session["title"] in {
            "新建对话",
            "新对话",
            title_preview(request),
        } else None

    def save_generated_title(self, workspace: str, conversation: str, old: str, title: str):
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversations SET title=?,title_generated=1 WHERE workspace=? AND id=? "
                "AND title=?",
                (title, workspace, conversation, old),
            )
        return self.conversation(workspace, conversation)

    def memories(self, workspace: str):
        self.workspace(workspace)
        with self.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM memories WHERE workspace=? ORDER BY rowid", (workspace,)
                )
            ]

    def search_memories(self, workspace: str, query: str, limit: int):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,label,value,document_id FROM memories "
                "WHERE workspace=? AND (instr(casefold(label),?)>0 OR instr(casefold(value),?)>0) "
                "ORDER BY updated_at DESC,rowid DESC LIMIT ?",
                (workspace, query, query, limit),
            )
            return [dict(row) for row in rows]

    def remember(self, workspace: str, label: str, value: str, *, only_if_absent: bool = False):
        with self._prepared_document(
            workspace, f"{label}.md", "source", f"{label}：{value}".encode("utf-8")
        ) as prepared:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                old = conn.execute(
                    "SELECT id,label,value,document_id FROM memories WHERE workspace=? AND label=?",
                    (workspace, label),
                ).fetchone()
                if old and only_if_absent:
                    return {**dict(old), "created": False}
                self._insert_prepared_document(conn, workspace, prepared)
                doc = prepared["response"]
                memory = old["id"] if old else uid()
                if old:
                    conn.execute(
                        "UPDATE documents SET role='archived' WHERE workspace=? AND id=?",
                        (workspace, old["document_id"]),
                    )
                conn.execute(
                    "INSERT INTO memories (id,workspace,label,value,document_id) "
                    "VALUES (?,?,?,?,?) "
                    "ON CONFLICT(workspace,label) DO UPDATE SET value=excluded.value, "
                    "document_id=excluded.document_id,updated_at=CURRENT_TIMESTAMP",
                    (memory, workspace, label, value, doc["id"]),
                )
            prepared["committed"] = True
        result = {"id": memory, "label": label, "value": value, "document_id": doc["id"]}
        if only_if_absent:
            result["created"] = True
        return result

    def delete_memory(self, workspace: str, memory_id: str):
        self.workspace(workspace)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM memories WHERE workspace=? AND id=?", (workspace, memory_id)
            ).fetchone()
            if row is None:
                raise NotFoundError("未找到该常用信息")
            conn.execute(
                "UPDATE documents SET role='archived' WHERE workspace=? AND id=?",
                (workspace, row["document_id"]),
            )
            conn.execute("DELETE FROM memories WHERE workspace=? AND id=?", (workspace, memory_id))
