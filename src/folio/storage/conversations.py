import json
from pathlib import Path

from folio.documents.artifact_read import artifact_blocks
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
                "SELECT id,label,value,category,document_id FROM memories "
                "WHERE workspace=? AND ("
                "instr(casefold(label),?)>0 OR "
                "instr(casefold(value),?)>0 OR "
                "instr(casefold(category),?)>0"
                ") "
                "ORDER BY updated_at DESC,rowid DESC LIMIT ?",
                (workspace, query, query, query, limit),
            )
            return [dict(row) for row in rows]

    def remember(
        self,
        workspace: str,
        label: str,
        value: str,
        *,
        category: str = "",
        only_if_absent: bool = False,
    ):
        category = category.strip()
        with self._prepared_document(
            workspace, f"{label}.md", "source", f"{label}：{value}".encode("utf-8")
        ) as prepared:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                old = conn.execute(
                    "SELECT id,label,value,category,document_id "
                    "FROM memories WHERE workspace=? AND label=?",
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
                    "INSERT INTO memories (id,workspace,label,value,category,document_id) "
                    "VALUES (?,?,?,?,?,?) "
                    "ON CONFLICT(workspace,label) DO UPDATE SET value=excluded.value, "
                    "category=excluded.category,document_id=excluded.document_id,"
                    "updated_at=CURRENT_TIMESTAMP",
                    (memory, workspace, label, value, category, doc["id"]),
                )
            prepared["committed"] = True
        result = {
            "id": memory,
            "label": label,
            "value": value,
            "category": category,
            "document_id": doc["id"],
        }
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

    def recent_sessions(
        self, workspace: str, *, exclude_conversation: str | None = None, limit: int = 8
    ) -> list[dict]:
        self.workspace(workspace)
        params: list = [workspace]
        exclude_clause = ""
        if exclude_conversation:
            exclude_clause = " AND c.id != ?"
            params.append(exclude_conversation)
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT c.id, c.title, c.updated_at, c.template_id, "
                "(SELECT d.name FROM documents d WHERE d.workspace=c.workspace "
                " AND d.id=c.template_id AND d.role!='archived') AS template_name, "
                "COUNT(t.id) AS task_count "
                "FROM conversations c "
                "JOIN tasks t ON t.workspace=c.workspace AND t.conversation_id=c.id "
                "AND t.status='completed' "
                f"WHERE c.workspace=?{exclude_clause} "
                "GROUP BY c.id ORDER BY c.updated_at DESC, c.rowid DESC LIMIT ?",
                params,
            ).fetchall()
            sessions = []
            for row in rows:
                conv_id = row["id"]
                last_task = conn.execute(
                    "SELECT request FROM tasks WHERE workspace=? AND conversation_id=? "
                    "AND status='completed' ORDER BY rowid DESC LIMIT 1",
                    (workspace, conv_id),
                ).fetchone()
                artifact_rows = conn.execute(
                    "SELECT DISTINCT a.name FROM artifacts a "
                    "JOIN tasks t ON t.workspace=a.workspace AND t.id=a.task "
                    "WHERE a.workspace=? AND t.conversation_id=? AND t.status='completed' "
                    "ORDER BY a.rowid DESC LIMIT 4",
                    (workspace, conv_id),
                ).fetchall()
                req = (last_task["request"] if last_task else "").strip()
                sessions.append(
                    {
                        "id": conv_id,
                        "title": row["title"],
                        "updated_at": row["updated_at"],
                        "template_id": row["template_id"],
                        "template_name": row["template_name"],
                        "task_count": row["task_count"],
                        "last_request_preview": req[:120] + ("…" if len(req) > 120 else ""),
                        "artifact_names": [r["name"] for r in artifact_rows],
                    }
                )
        return sessions

    def session_bundle(
        self,
        workspace: str,
        conversation_id: str,
        *,
        include_artifacts: bool = True,
        include_documents: bool = True,
    ) -> dict:
        session = self.conversation(workspace, conversation_id)
        with self.connect() as conn:
            task_rows = conn.execute(
                "SELECT id, request, result, template_id, supplementary_document_ids, created_at "
                "FROM tasks WHERE workspace=? AND conversation_id=? AND status='completed' "
                "ORDER BY rowid DESC LIMIT 6",
                (workspace, conversation_id),
            ).fetchall()
            task_rows = list(reversed(task_rows))
            turns = []
            doc_ids: list[str] = []
            if session.get("template_id"):
                doc_ids.append(session["template_id"])
            for row in task_rows:
                result_data = json.loads(row["result"] or "{}")
                reply = (result_data.get("message") or "").strip()
                supp = json.loads(row["supplementary_document_ids"] or "[]")
                if row["template_id"]:
                    doc_ids.append(row["template_id"])
                doc_ids.extend(supp)
                turns.append(
                    {
                        "task_id": row["id"],
                        "request": row["request"],
                        "reply": reply[:600] + ("…" if len(reply) > 600 else ""),
                        "supplementary_document_ids": supp,
                    }
                )
            artifacts_out = []
            if include_artifacts:
                art_rows = conn.execute(
                    "SELECT a.id, a.name, a.path, a.report FROM artifacts a "
                    "JOIN tasks t ON t.workspace=a.workspace AND t.id=a.task "
                    "WHERE a.workspace=? AND t.conversation_id=? AND t.status='completed' "
                    "ORDER BY a.rowid DESC LIMIT 4",
                    (workspace, conversation_id),
                ).fetchall()
                for idx, art in enumerate(art_rows):
                    report = json.loads(art["report"] or "{}")
                    entry = {
                        "id": art["id"],
                        "name": art["name"],
                        "kind": report.get("kind", ""),
                        "missing": report.get("missing") or [],
                        "written_count": report.get("written_count"),
                    }
                    if idx == 0:
                        path = Path(art["path"])
                        if path.is_file():
                            try:
                                blocks = [
                                    {"address": b["address"], "text": b["text"]}
                                    for b in artifact_blocks(path, report)
                                    if (b.get("text") or "").strip()
                                ][:40]
                                chars = 0
                                kept = []
                                for b in blocks:
                                    if chars + len(b["text"]) > 4000:
                                        break
                                    kept.append(b)
                                    chars += len(b["text"])
                                entry["blocks_preview"] = kept
                            except Exception:
                                pass
                    artifacts_out.append(entry)
            documents_out = []
            unique_doc_ids = list(dict.fromkeys(d for d in doc_ids if d))
            if include_documents and unique_doc_ids:
                placeholders = ",".join("?" for _ in unique_doc_ids)
                doc_rows = conn.execute(
                    f"SELECT id, name, role, doc_type, summary FROM documents "
                    f"WHERE workspace=? AND role!='archived' AND id IN ({placeholders})",
                    [workspace, *unique_doc_ids],
                ).fetchall()
                documents_out = [dict(r) for r in doc_rows]
        return {
            "id": session["id"],
            "title": session["title"],
            "template_id": session.get("template_id"),
            "turns": turns,
            "artifacts": artifacts_out,
            "documents": documents_out,
        }

    def session_document_groups(self, workspace: str) -> dict:
        """Group active workspace documents by the sessions that touched or declared them."""
        self.workspace(workspace)
        with self.connect() as conn:
            docs = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name, role, doc_type, summary, created_at "
                    "FROM documents WHERE workspace=? AND role!='archived' ORDER BY rowid DESC",
                    (workspace,),
                ).fetchall()
            ]
            doc_map = {doc["id"]: doc for doc in docs}
            conv_rows = conn.execute(
                "SELECT c.id, c.title, c.updated_at, c.template_id, "
                "d.name AS template_name "
                "FROM conversations c "
                "LEFT JOIN documents d ON d.workspace=c.workspace AND d.id=c.template_id "
                "WHERE c.workspace=? ORDER BY c.updated_at DESC, c.rowid DESC",
                (workspace,),
            ).fetchall()
            task_rows = conn.execute(
                "SELECT id, conversation_id, template_id, supplementary_document_ids "
                "FROM tasks WHERE workspace=? ORDER BY rowid DESC",
                (workspace,),
            ).fetchall()
            event_rows = conn.execute(
                "SELECT e.task, e.payload FROM events e "
                "JOIN tasks t ON t.id=e.task "
                "WHERE t.workspace=? AND e.kind='tool_end'",
                (workspace,),
            ).fetchall()

        task_refs: dict[str, list[str]] = {}
        for row in event_rows:
            payload = json.loads(row["payload"] or "{}")
            refs = [
                ref["id"]
                for ref in payload.get("refs", [])
                if ref.get("kind") == "document" and isinstance(ref.get("id"), str)
            ]
            if refs:
                task_refs.setdefault(row["task"], []).extend(refs)

        tasks_by_conv: dict[str, list] = {}
        for row in task_rows:
            if row["conversation_id"]:
                tasks_by_conv.setdefault(row["conversation_id"], []).append(row)

        assigned_ids: set[str] = set()
        sessions: list[dict] = []
        for conv in conv_rows:
            conv_id = conv["id"]
            conv_tasks = tasks_by_conv.get(conv_id, [])
            interest_ids: list[str] = []
            if conv["template_id"]:
                interest_ids.append(conv["template_id"])
            for task in conv_tasks:
                if task["template_id"]:
                    interest_ids.append(task["template_id"])
                supp = json.loads(task["supplementary_document_ids"] or "[]")
                interest_ids.extend(doc_id for doc_id in supp if isinstance(doc_id, str))
                interest_ids.extend(task_refs.get(task["id"], []))

            ordered_ids = [
                doc_id for doc_id in dict.fromkeys(interest_ids) if doc_id in doc_map
            ]
            if not ordered_ids and not conv_tasks:
                continue
            assigned_ids.update(ordered_ids)
            sessions.append(
                {
                    "id": conv_id,
                    "title": conv["title"],
                    "updated_at": conv["updated_at"],
                    "template_id": conv["template_id"],
                    "template_name": conv["template_name"],
                    "task_count": len(conv_tasks),
                    "document_ids": ordered_ids,
                    "documents": [doc_map[doc_id] for doc_id in ordered_ids],
                }
            )

        unlinked = [doc for doc in docs if doc["id"] not in assigned_ids]
        return {"sessions": sessions, "unlinked": unlinked}
