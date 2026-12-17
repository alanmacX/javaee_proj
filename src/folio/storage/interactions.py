"""Task interactions recorded alongside the workspace-scoped execution history."""

import json

from folio.errors import ConversationBusy


class InteractionRecords:
    def _item_decisions(self, workspace, task, *, event_kind: str, field: str):
        current = self.task(workspace, task)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT t.id,e.payload FROM events e JOIN tasks t ON t.id=e.task "
                "WHERE t.workspace=? AND e.kind=? AND "
                "(t.id=? OR t.conversation_id=?) ORDER BY e.seq",
                (workspace, event_kind, task, current["conversation_id"]),
            ).fetchall()
        approved, rejected = set(), set()
        for row in rows:
            decision = json.loads(row["payload"])
            if decision["approved"]:
                approved.update(decision[field])
            elif row["id"] == task:
                rejected.update(decision[field])
        return approved, rejected

    @staticmethod
    def _pending_confirmation(conn, workspace, task, *, ask_kind: str, decision_kind: str):
        row = conn.execute(
            "SELECT e.seq,e.kind,e.payload FROM events e JOIN tasks t ON t.id=e.task "
            "WHERE t.workspace=? AND t.id=? AND t.status='running' "
            "AND e.kind IN (?,?) ORDER BY e.seq DESC LIMIT 1",
            (workspace, task, ask_kind, decision_kind),
        ).fetchone()
        if row and row["kind"] == ask_kind:
            return {"id": row["seq"], **json.loads(row["payload"])}
        return None

    def _decide_confirmation(
        self,
        workspace,
        task,
        request_id,
        approved,
        *,
        ask_kind: str,
        decision_kind: str,
        field: str,
        expired_message: str,
    ):
        current = self.task(workspace, task)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            pending = self._pending_confirmation(
                conn, workspace, task, ask_kind=ask_kind, decision_kind=decision_kind
            )
            if not pending or pending["id"] != request_id:
                raise ConversationBusy(expired_message)
            payload = {
                "request_id": request_id,
                "approved": approved,
                field: [item["id"] for item in pending[field]],
            }
            conn.execute(
                "INSERT INTO events (task,kind,payload) VALUES (?,?,?)",
                (task, decision_kind, json.dumps(payload, ensure_ascii=False)),
            )
        return current

    def file_decisions(self, workspace, task):
        return self._item_decisions(
            workspace, task, event_kind="file_decision", field="files"
        )

    @staticmethod
    def _pending_files(conn, workspace, task):
        return InteractionRecords._pending_confirmation(
            conn, workspace, task, ask_kind="file_confirmation", decision_kind="file_decision"
        )

    def pending_files(self, workspace, task):
        with self.connect() as conn:
            return self._pending_files(conn, workspace, task)

    def decide_files(self, workspace, task, request_id, approved):
        return self._decide_confirmation(
            workspace,
            task,
            request_id,
            approved,
            ask_kind="file_confirmation",
            decision_kind="file_decision",
            field="files",
            expired_message="这次文件确认已失效，请刷新任务状态",
        )

    def session_decisions(self, workspace, task):
        return self._item_decisions(
            workspace, task, event_kind="session_decision", field="sessions"
        )

    def pending_sessions(self, workspace, task):
        with self.connect() as conn:
            return self._pending_confirmation(
                conn,
                workspace,
                task,
                ask_kind="session_confirmation",
                decision_kind="session_decision",
            )

    def decide_sessions(self, workspace, task, request_id, approved):
        return self._decide_confirmation(
            workspace,
            task,
            request_id,
            approved,
            ask_kind="session_confirmation",
            decision_kind="session_decision",
            field="sessions",
            expired_message="这次跨会话授权已失效，请刷新任务状态",
        )

    def suggest_memory(self, workspace, task, label, value, category=""):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM memories WHERE workspace=? AND label=? AND value=? AND category=?",
                (workspace, label, value, category),
            ).fetchone():
                return {"status": "already_saved"}
            if not conn.execute(
                "SELECT 1 FROM tasks WHERE workspace=? AND id=? AND status='running'",
                (workspace, task),
            ).fetchone():
                raise ConversationBusy("当前任务无法建议保存常用信息")
            candidates = [json.loads(row[0]) for row in conn.execute(
                "SELECT payload FROM events WHERE task=? AND kind='memory_suggestion'",
                (task,),
            )]
            candidate = {"label": label, "value": value, "category": category.strip()}
            if candidate not in candidates and len(candidates) < 8:
                conn.execute(
                    "INSERT INTO events (task,kind,payload) VALUES (?,'memory_suggestion',?)",
                    (task, json.dumps(candidate, ensure_ascii=False)),
                )
            return {"status": "pending_user_confirmation"}

    def decide_memory(self, workspace, task, request_id, approved):
        self.task(workspace, task)
        candidate = next((
            item for item in self.memory_suggestions(workspace, task) if item["id"] == request_id
        ), None)
        if candidate is None:
            return
        if approved:
            saved = self.remember(
                workspace,
                candidate["label"],
                candidate["value"],
                category=candidate.get("category", ""),
                only_if_absent=True,
            )
            if saved["value"] != candidate["value"]:
                raise ConversationBusy("已有同名常用信息，请在常用信息页核对后更新")
        self.event(workspace, task, "memory_decision", {"id": request_id, "approved": approved})

    def memory_suggestions(self, workspace, task):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT e.seq,e.kind,e.payload FROM events e JOIN tasks t ON t.id=e.task "
                "WHERE t.workspace=? AND t.id=? AND t.status='completed' "
                "AND e.kind IN ('memory_suggestion','memory_decision') ORDER BY e.seq",
                (workspace, task),
            ).fetchall()
        pending = {}
        for row in rows:
            payload = json.loads(row["payload"])
            if row["kind"] == "memory_suggestion":
                pending[row["seq"]] = payload
            else:
                pending.pop(payload["id"], None)
        return [{"id": key, **value} for key, value in pending.items()]
