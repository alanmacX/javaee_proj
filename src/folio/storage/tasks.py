import json

from folio.errors import ConversationBusy, NotFoundError
from folio.storage.common import title_preview, uid


class TaskRecords:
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
                    "SELECT id FROM tasks WHERE workspace=? AND conversation_id=? "
                    "AND status IN ('queued','running')",
                    (workspace, conversation),
                ).fetchone()
                if active:
                    raise ConversationBusy("请等待当前回复生成完毕")
                conn.execute(
                    "UPDATE conversations SET title=CASE WHEN title IN ('新对话','新建对话') "
                    "THEN ? ELSE title END, "
                    "template_id=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (title_preview(request), template, conversation),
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
            raise NotFoundError("未找到该任务")
        item = dict(row)
        item["result"] = json.loads(item["result"]) if item["result"] else None
        return item

    def task_history(self, workspace: str, task: str):
        with self.connect() as conn:
            current = conn.execute(
                "SELECT rowid,id,request,conversation_id,template_id FROM tasks "
                "WHERE id=? AND workspace=?",
                (task, workspace),
            ).fetchone()
            if current is None:
                raise NotFoundError("未找到该任务")
            if current["conversation_id"] is None:
                return [dict(current, has_output=False, has_reply=False)]
            rows = conn.execute(
                "SELECT id,request,template_id,result IS NOT NULL AS has_reply, "
                "EXISTS(SELECT 1 FROM artifacts WHERE artifacts.task=tasks.id) AS has_output "
                "FROM tasks WHERE workspace=? AND conversation_id=? AND rowid<=? "
                "ORDER BY rowid DESC LIMIT 20",
                (workspace, current["conversation_id"], current["rowid"]),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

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

    def finish_task(self, task: str, status: str, result=None, error=None, duration_ms=None):
        payload = {"status": status}
        if error:
            payload["error"] = error
        if duration_ms is not None:
            payload["duration_ms"] = duration_ms
        with self.connect() as conn:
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
