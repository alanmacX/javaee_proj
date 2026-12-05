from folio.errors import ConversationBusy, NotFoundError
from folio.storage.common import title_preview, uid


class ConversationRecords:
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
                "SELECT * FROM conversations WHERE workspace=? AND id=?", (workspace, conversation)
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

    def title_request(self, workspace: str, conversation: str):
        session = self.conversation(workspace, conversation)
        with self.connect() as conn:
            first = conn.execute(
                "SELECT request FROM tasks WHERE workspace=? AND conversation_id=? "
                "ORDER BY rowid LIMIT 1",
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
                "UPDATE conversations SET title=? WHERE workspace=? AND id=? AND title=?",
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
                raise NotFoundError("未找到该常用信息")
            conn.execute("UPDATE documents SET role='archived' WHERE id=?", (row["document_id"],))
            conn.execute("DELETE FROM memories WHERE workspace=? AND id=?", (workspace, memory_id))
