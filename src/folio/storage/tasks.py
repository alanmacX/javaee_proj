import json

from folio.errors import ConversationBusy, NotFoundError
from folio.storage.cleanup import (
    discard_intermediate_artifacts,
    discard_task_artifacts,
    drain_cleanup,
)
from folio.storage.common import title_preview, uid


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
    ):
        self.workspace(workspace)
        task = uid()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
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
                    "SELECT role FROM documents WHERE workspace=? AND id=?", (workspace, template)
                ).fetchone()
                if doc is None:
                    raise NotFoundError("未找到该文档")
                if doc["role"] != "template":
                    raise ValueError("所选文件不是有效的待填表格")
            if base_artifact_id:
                base = conn.execute(
                    "SELECT t.id,t.conversation_id FROM artifacts a JOIN tasks t "
                    "ON t.workspace=a.workspace AND t.id=a.task WHERE a.workspace=? AND a.id=?",
                    (workspace, base_artifact_id),
                ).fetchone()
                if base is None:
                    raise NotFoundError("未找到所选生成文件")
                derived = base["conversation_id"] is None and conn.execute(
                    "SELECT 1 FROM conversations WHERE workspace=? AND id=? AND origin_task_id=?",
                    (workspace, conversation, base["id"]),
                ).fetchone()
                if base["conversation_id"] != conversation and not derived:
                    raise ValueError("请在生成文件所属对话中继续补全")
            if conversation:
                active = conn.execute(
                    "SELECT id FROM tasks WHERE workspace=? AND conversation_id=? "
                    "AND status IN ('queued','running')",
                    (workspace, conversation),
                ).fetchone()
                if active:
                    raise ConversationBusy("请等待当前回复生成完毕")
                conn.execute(
                    "UPDATE conversations SET title=CASE WHEN title IN ('新对话','新建对话') "
                    "THEN ? ELSE title END, "
                    "template_id=?,updated_at=CURRENT_TIMESTAMP WHERE workspace=? AND id=?",
                    (title_preview(request), template, workspace, conversation),
                )
            conn.execute(
                "INSERT INTO tasks "
                "(id,workspace,request,template_id,conversation_id,base_artifact_id,allow_memory) "
                "VALUES (?,?,?,?,?,?,?)",
                (task, workspace, request, template, conversation, base_artifact_id, allow_memory),
            )
        return self.task(workspace, task)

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

    def start_task(self, task: str):
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE tasks SET status='running' WHERE id=? AND status='queued'", (task,)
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
        if duration_ms is not None:
            payload["duration_ms"] = duration_ms
        with self.connect() as conn:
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

    @staticmethod
    def _add_status_event(conn, task: str, payload: dict):
        conn.execute(
            "INSERT INTO events (task,kind,payload) VALUES (?,'status',?)",
            (task, json.dumps(payload, ensure_ascii=False)),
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
