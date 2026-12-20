import json
from hashlib import sha256
from pathlib import Path

from folio.errors import ConversationBusy, NotFoundError
from folio.storage.cleanup import (
    discard_intermediate_artifacts,
    discard_task_artifacts,
    drain_cleanup,
)
from folio.storage.common import title_preview, uid


def task_request_fingerprint(
    request, template, conversation, clear_template, base_artifact_id, allow_memory,
    supplementary_document_ids, thinking_mode=None, annotation_ids=None,
):
    fields = [
        request, template, conversation, clear_template, base_artifact_id, allow_memory,
        sorted(set(supplementary_document_ids or [])),
    ]
    if thinking_mode is not None:
        fields.append(thinking_mode)
    if annotation_ids:
        fields.append(sorted(set(annotation_ids)))
    encoded = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


class TaskRecords:
    def create_task(
        self,
        workspace: str,
        request: str,
        template: str | None,
        conversation: str | None = None,
        clear_template: bool = False,
        *,
        base_artifact_id: str | None = None,
        allow_memory: bool = False,
        thinking_mode: str | None = None,
        effective_thinking_mode: str | None = None,
        operation_id: str | None = None,
        supplementary_document_ids: list[str] | None = None,
        annotation_ids: list[str] | None = None,
    ):
        self.workspace(workspace)
        supplementary = sorted(set(supplementary_document_ids or []))
        annotations = [aid for aid in dict.fromkeys(annotation_ids or []) if aid]
        fingerprint = task_request_fingerprint(
            request, template, conversation, clear_template, base_artifact_id,
            allow_memory, supplementary, thinking_mode, annotations,
        )
        if operation_id is not None and (not operation_id.strip() or len(operation_id) > 200):
            raise ValueError("发送操作标识须为 1 至 200 个字符")
        task = uid()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if operation_id and (existing := self._task_operation(
                conn, workspace, operation_id, fingerprint
            )):
                return self.task(workspace, existing)
            for document_id in supplementary:
                if not conn.execute(
                    "SELECT 1 FROM documents d WHERE d.workspace=? AND d.id=? "
                    "AND d.role='source' AND NOT EXISTS (SELECT 1 FROM memories m "
                    "WHERE m.workspace=d.workspace AND m.document_id=d.id)",
                    (workspace, document_id),
                ).fetchone():
                    raise NotFoundError("未找到所选的有效补充资料")
            if conversation:
                session = conn.execute(
                    "SELECT template_id FROM conversations WHERE workspace=? AND id=?",
                    (workspace, conversation),
                ).fetchone()
                if session is None:
                    raise NotFoundError("未找到该对话")
                template = None if clear_template else template or session["template_id"]
            if template:
                doc = conn.execute(
                    "SELECT role, path FROM documents WHERE workspace=? AND id=?",
                    (workspace, template),
                ).fetchone()
                if doc is None:
                    raise NotFoundError("未找到该文档")
                if doc["role"] == "archived" or Path(doc["path"]).suffix.lower() not in {
                    ".docx",
                    ".xlsx",
                }:
                    raise ValueError("所选文件不是有效的待填表格")
            if base_artifact_id:
                base = conn.execute(
                    "SELECT t.id,t.conversation_id,t.status FROM artifacts a JOIN tasks t "
                    "ON t.workspace=a.workspace AND t.id=a.task WHERE a.workspace=? AND a.id=?",
                    (workspace, base_artifact_id),
                ).fetchone()
                if base is None:
                    raise NotFoundError("未找到所选生成文件")
                if base["status"] == "recovery_failed":
                    raise ConversationBusy("生成文件所属任务尚待恢复，请先重试任务收尾")
                derived = base["conversation_id"] is None and conn.execute(
                    "SELECT 1 FROM conversations WHERE workspace=? AND id=? AND origin_task_id=?",
                    (workspace, conversation, base["id"]),
                ).fetchone()
                if base["conversation_id"] != conversation and not derived:
                    raise ValueError("请在生成文件所属对话中继续补全")
            if conversation:
                active = conn.execute(
                    "SELECT id,status FROM tasks WHERE workspace=? AND conversation_id=? "
                    "AND (status IN ('queued','running') OR (status='recovery_failed' "
                    "AND EXISTS (SELECT 1 FROM pending_task_completions p "
                    "WHERE p.workspace=tasks.workspace AND p.task=tasks.id)))",
                    (workspace, conversation),
                ).fetchone()
                if active:
                    if active["status"] == "recovery_failed":
                        raise ConversationBusy("该对话有待恢复的任务，请先重试恢复")
                    raise ConversationBusy("请等待当前回复生成完毕")
                conn.execute(
                    "UPDATE conversations SET title=CASE WHEN title IN ('新对话','新建对话') "
                    "THEN ? ELSE title END, "
                    "template_id=?,updated_at=CURRENT_TIMESTAMP WHERE workspace=? AND id=?",
                    (title_preview(request), template, workspace, conversation),
                )
            conn.execute(
                "INSERT INTO tasks "
                "(id,workspace,request,template_id,conversation_id,base_artifact_id,allow_memory,"
                "supplementary_document_ids,annotation_ids,thinking_mode,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,strftime('%Y-%m-%d %H:%M:%f','now'))",
                (task, workspace, request, template, conversation, base_artifact_id, allow_memory,
                 json.dumps(supplementary), json.dumps(annotations),
                 effective_thinking_mode or thinking_mode),
            )
            if operation_id:
                conn.execute("INSERT INTO task_operations VALUES (?,?,?,?)",
                             (workspace, operation_id, fingerprint, task))
        return self.task(workspace, task)

    @staticmethod
    def _task_operation(conn, workspace, operation_id, fingerprint):
        receipt = conn.execute(
            "SELECT task_id,fingerprint FROM task_operations WHERE workspace=? AND operation_id=?",
            (workspace, operation_id),
        ).fetchone()
        if receipt and receipt["fingerprint"] != fingerprint:
            raise ValueError("该发送操作标识已用于不同内容，请开始新一次发送")
        return receipt["task_id"] if receipt else None

    def replayed_task(self, workspace, operation_id, fingerprint):
        self.workspace(workspace)
        if not operation_id:
            return None
        with self.connect() as conn:
            task = self._task_operation(conn, workspace, operation_id, fingerprint)
        return self.task(workspace, task) if task else None

    def active_tasks(self, workspace: str):
        self.workspace(workspace)
        with self.connect() as conn:
            ids = [row[0] for row in conn.execute(
                "SELECT id FROM tasks WHERE workspace=? AND status IN ('queued','running') "
                "ORDER BY rowid", (workspace,),
            )]
        return [self.task(workspace, task) for task in ids]

    def task(self, workspace: str, task: str):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE workspace=? AND id=?", (workspace, task)
            ).fetchone()
        if row is None:
            raise NotFoundError("未找到该任务")
        item = dict(row)
        item["result"] = json.loads(item["result"]) if item["result"] else None
        item["supplementary_document_ids"] = json.loads(item["supplementary_document_ids"] or "[]")
        item["annotation_ids"] = json.loads(item.get("annotation_ids") or "[]")
        return item

    def set_task(
        self,
        workspace: str,
        task: str,
        status: str,
        result=None,
        error=None,
        duration_ms: int | None = None,
    ):
        with self.connect() as conn:
            if duration_ms is not None:
                conn.execute(
                    "UPDATE tasks SET status=?,result=?,error=?,duration_ms=? "
                    "WHERE workspace=? AND id=?",
                    (
                        status,
                        json.dumps(result, ensure_ascii=False) if result is not None else None,
                        error,
                        duration_ms,
                        workspace,
                        task,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE tasks SET status=?,result=?,error=? WHERE workspace=? AND id=?",
                    (
                        status,
                        json.dumps(result, ensure_ascii=False) if result is not None else None,
                        error,
                        workspace,
                        task,
                    ),
                )

    def start_task(self, workspace: str, task: str):
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE tasks SET status='running' "
                "WHERE workspace=? AND id=? AND status='queued'",
                (workspace, task),
            ).rowcount
            if changed:
                self._add_status_event(conn, task, {"status": "running"})
        return bool(changed)

    def finish_task(
        self, workspace: str, task: str, status: str, result=None, error=None, duration_ms=None
    ):
        payload = {"status": status}
        if error:
            payload["error"] = error
        with self.connect() as conn:
            clock = conn.execute(
                "SELECT max(0,round((julianday('now')-julianday(created_at))*86400000)) "
                "FROM tasks WHERE workspace=? AND id=?",
                (workspace, task),
            ).fetchone()
            if clock is None:
                raise NotFoundError("未找到该任务")
            duration_ms = max(int(clock[0] or 0), duration_ms or 0)
            payload["duration_ms"] = duration_ms
            if result is not None and "duration_ms" in result:
                result = {**result, "duration_ms": duration_ms}
            updated = conn.execute(
                "UPDATE tasks SET status=?,result=?,error=?,duration_ms=? "
                "WHERE workspace=? AND id=?",
                (
                    status,
                    json.dumps(result, ensure_ascii=False) if result is not None else None,
                    error,
                    duration_ms,
                    workspace,
                    task,
                ),
            )
            if not updated.rowcount:
                raise NotFoundError("未找到该任务")
            if status == "completed":
                conn.execute(
                    "UPDATE extractions SET pending=0 "
                    "WHERE workspace=? AND task_id=? AND pending=1",
                    (workspace, task),
                )
            else:
                discard_task_artifacts(conn, workspace, task, pending_only=True)
            discard_intermediate_artifacts(conn, workspace, task)
            conn.execute(
                "DELETE FROM pending_task_completions WHERE workspace=? AND task=?",
                (workspace, task),
            )
            self._add_status_event(conn, task, payload)
        drain_cleanup(self, workspace)

    def stage_task_completion(self, workspace, task, status, result, error, duration_ms):
        self.task(workspace, task)
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO pending_task_completions "
                "(workspace,task,status,result,error,duration_ms) "
                "SELECT workspace,id,?,?,?,? FROM tasks WHERE workspace=? AND id=? "
                "AND status IN ('queued','running') "
                "ON CONFLICT(workspace,task) DO UPDATE SET status=excluded.status, "
                "result=excluded.result,error=excluded.error,duration_ms=excluded.duration_ms",
                (status, json.dumps(result, ensure_ascii=False) if result is not None else None,
                 error, duration_ms, workspace, task),
            )

    def pending_task_completion(self, workspace, task):
        self.task(workspace, task)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT status,result,error,duration_ms FROM pending_task_completions "
                "WHERE workspace=? AND task=?", (workspace, task),
            ).fetchone()
        if row is None:
            return None
        return {**dict(row), "result": json.loads(row["result"]) if row["result"] else None}

    def fail_task_recovery(self, workspace, task, error):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT status FROM tasks WHERE workspace=? AND id=?", (workspace, task)
            ).fetchone()
            if current is None:
                return
            if current["status"] not in {"queued", "running", "recovery_failed"}:
                return  # Business commit succeeded; checkpoint cleanup can wait.
            conn.execute(
                "INSERT OR IGNORE INTO pending_task_completions "
                "(workspace,task,status,error) VALUES (?,?,'failed',?)",
                (workspace, task, "任务执行中断，请重新发送"),
            )
            conn.execute(
                "UPDATE tasks SET status='recovery_failed',error=? WHERE workspace=? AND id=?",
                (error, workspace, task),
            )
            self._add_status_event(conn, task, {"status": "recovery_failed", "error": error})

    def begin_task_recovery(self, workspace, task):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            changed = conn.execute(
                "UPDATE tasks SET status='running',error=NULL WHERE workspace=? AND id=? "
                "AND status='recovery_failed' AND EXISTS (SELECT 1 FROM pending_task_completions p "
                "WHERE p.workspace=tasks.workspace AND p.task=tasks.id)", (workspace, task),
            )
            if not changed.rowcount:
                self.task(workspace, task)
                raise ConversationBusy("该任务当前无需恢复或已在恢复中")
            conn.execute(
                "UPDATE pending_task_completions SET recovery_attempted=1 "
                "WHERE workspace=? AND task=?", (workspace, task),
            )
            self._add_status_event(conn, task, {"status": "running"})
        return self.task(workspace, task)

    def interrupt_recovery_attempts(self, workspace):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id FROM tasks t WHERE workspace=? AND status IN ('queued','running') "
                "AND EXISTS (SELECT 1 FROM pending_task_completions p "
                "WHERE p.workspace=t.workspace "
                "AND p.task=t.id AND p.recovery_attempted=1)", (workspace,),
            ).fetchall()
            for row in rows:
                error = "恢复过程已中断，恢复记录已保留，请重试恢复"
                conn.execute(
                    "UPDATE tasks SET status='recovery_failed',error=? WHERE workspace=? AND id=?",
                    (error, workspace, row["id"]),
                )
                self._add_status_event(
                    conn, row["id"], {"status": "recovery_failed", "error": error}
                )

    @staticmethod
    def _add_status_event(conn, task: str, payload: dict):
        conn.execute(
            "INSERT INTO events (task,kind,payload,created_at) "
            "VALUES (?,'status',?,strftime('%Y-%m-%d %H:%M:%f','now'))",
            (task, json.dumps(payload, ensure_ascii=False)),
        )

    def event(self, workspace: str, task: str, kind: str, payload):
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO events (task,kind,payload) "
                "SELECT id,?,? FROM tasks WHERE workspace=? AND id=?",
                (
                    kind,
                    json.dumps(payload, ensure_ascii=False, default=str),
                    workspace,
                    task,
                ),
            )

    def resumed_task_durations(self, workspace, task_ids):
        """Reconstruct old wall-clock durations when a resume used to reset the timer."""
        if not task_ids:
            return {}
        slots = ",".join("?" for _ in task_ids)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT t.id,round((julianday(e.created_at)-julianday(t.created_at))*86400000) "
                "FROM tasks t JOIN events e ON e.task=t.id WHERE t.workspace=? "
                f"AND t.id IN ({slots}) AND e.kind='status' "
                "AND json_extract(e.payload,'$.status')=t.status "
                "AND EXISTS (SELECT 1 FROM events c WHERE c.task=t.id AND c.kind='file_decision') "
                "ORDER BY e.seq",
                (workspace, *task_ids),
            )
            return {row[0]: int(row[1]) for row in rows if row[1] is not None}

    def previous_tool_attempt(self, workspace, task, actor, name, resource_key):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT e.kind,e.payload FROM events e JOIN tasks t ON t.id=e.task "
                "WHERE t.workspace=? AND e.task=? AND e.kind IN ('tool_end','tool_error') "
                "AND json_extract(e.payload,'$.actor')=? AND json_extract(e.payload,'$.name')=? "
                "AND json_extract(e.payload,'$.resource_key')=? ORDER BY e.seq DESC LIMIT 1",
                (workspace, task, actor, name, resource_key),
            ).fetchone()
        return json.loads(row["payload"]) if row and row["kind"] == "tool_error" else None

    def trace_reference_resources(self, workspace, groups):
        resources = {}
        tables = {"document": "documents", "artifact": "artifacts", "task_input": "tasks"}
        with self.connect() as conn:
            for kind, table in tables.items():
                ids = sorted(set(groups.get(kind, [])))
                for start in range(0, len(ids), 400):
                    batch = ids[start:start + 400]
                    slots = ",".join("?" for _ in batch)
                    if kind == "artifact":
                        statement = (
                            "SELECT a.id,a.path,a.name FROM artifacts a JOIN tasks t "
                            "ON t.workspace=a.workspace AND t.id=a.task "
                            f"WHERE a.workspace=? AND a.id IN ({slots}) "
                            "AND t.status!='recovery_failed'"
                        )
                    else:
                        fields = "id" if kind == "task_input" else "id,path,name"
                        statement = (
                            f"SELECT {fields} FROM {table} WHERE workspace=? AND id IN ({slots})"
                        )
                    for row in conn.execute(statement, (workspace, *batch)):
                        resources[kind, row["id"]] = dict(row)
        return resources

    def events(self, workspace: str, task: str, after: int = 0):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT e.* FROM events e JOIN tasks t ON t.id=e.task "
                "WHERE t.workspace=? AND e.task=? AND e.seq>? ORDER BY e.seq LIMIT 200",
                (workspace, task, after),
            ).fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]

    def has_active_tasks(self):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM tasks WHERE status IN ('queued','running') LIMIT 1"
            ).fetchone()
        return row is not None

    def interrupt_pending_jobs(self):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for row in conn.execute(
                "SELECT workspace,id FROM tasks WHERE status IN ('queued','running')"
            ).fetchall():
                discard_task_artifacts(conn, row["workspace"], row["id"], pending_only=True)
                discard_intermediate_artifacts(conn, row["workspace"], row["id"])
            conn.execute(
                "UPDATE tasks SET status='interrupted',error=? "
                "WHERE status IN ('queued','running')",
                ("服务已重启，当前任务中断，请重新发送",),
            )
            conn.execute(
                "UPDATE classifications SET status='failed',error=? "
                "WHERE status IN ('queued','running')",
                ("服务已重启，分类任务中断",),
            )
            conn.execute(
                "DELETE FROM pending_task_completions WHERE EXISTS "
                "(SELECT 1 FROM tasks t WHERE t.workspace=pending_task_completions.workspace "
                "AND t.id=pending_task_completions.task AND t.status='interrupted')"
            )
