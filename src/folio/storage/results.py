import json

from folio.errors import ArtifactSuperseded, NotFoundError
from folio.storage.common import uid

_SUPERSEDED = """EXISTS (
    SELECT 1 FROM artifacts AS successor
    WHERE successor.task=a.task AND successor.workspace=a.workspace
    AND (
        json_extract(successor.report,'$.base_artifact_id')=a.id
        OR json_extract(successor.report,'$.parent_artifact_id')=a.id
    )
)"""


def partial_artifact_metadata(status):
    if status in {"failed", "cancelled", "interrupted"}:
        return {
            "partial": True,
            "partial_reason": "任务未完成，已生成文件保留；继续处理前请核对内容",
        }
    return {}


def _artifact_report(report, status):
    parsed = json.loads(report)
    parsed.pop("partial", None)
    parsed.pop("partial_reason", None)
    return {**parsed, **partial_artifact_metadata(status)}


def _artifact_metadata(row):
    item = dict(row)
    status = item.pop("task_status")
    return {**item, **partial_artifact_metadata(status)}


def _version_entry(row) -> dict:
    report = json.loads(row["report"] or "{}")
    parent_id = report.get("parent_artifact_id")
    base_id = report.get("base_artifact_id")
    patches = report.get("patches") or report.get("fields") or []
    valid_patches = [p for p in patches if isinstance(p, dict)]
    link_type = "edit" if parent_id else ("continue" if base_id else "initial")
    request_text = (row["request"] or "").strip()
    summary = request_text[:40] + ("…" if len(request_text) > 40 else "")
    return {
        "id": row["id"],
        "name": row["name"],
        "task_id": row["task"],
        "parent_id": parent_id or base_id or None,
        "link_type": link_type,
        "kind": report.get("kind") or "",
        "created_at": row["created_at"],
        "filled_count": len(valid_patches),
        "operation_count": report.get("operation_count"),
        "manual_count": sum(1 for p in valid_patches if p.get("source") == "人工修订"),
        "missing_count": len(report.get("missing") or []),
        "resolved_count": len(report.get("resolved_this_run") or []),
        "request_summary": summary if link_type != "edit" else "",
    }


def _searchable_report_summary(report_json: str) -> str:
    report = json.loads(report_json)
    parts = []
    for key in ("summary", "title", "notices", "missing", "operations"):
        value = report.get(key)
        parts.extend(value if isinstance(value, list) else [value])
    texts = (part.strip() for part in parts if isinstance(part, str) and part.strip())
    return " · ".join(dict.fromkeys(texts))


class ResultRecords:
    def save_artifact(self, workspace, task, artifact, path, report, name, records=()):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            owner = conn.execute(
                "SELECT status FROM tasks WHERE workspace=? AND id=?", (workspace, task)
            ).fetchone()
            if owner is None:
                raise NotFoundError("未找到该任务")
            if records and owner["status"] not in {"queued", "running"}:
                raise ValueError("已结束的任务无法继续提取记录")
            parent_id = report.get("parent_artifact_id")
            if base_id := parent_id or report.get("base_artifact_id"):
                # Serialize competing continuations before publishing a new artifact.
                base = conn.execute(
                    f"SELECT task,{_SUPERSEDED} AS superseded FROM artifacts AS a "
                    "WHERE a.id=? AND a.workspace=?",
                    (base_id, workspace),
                ).fetchone()
                if base is None or (parent_id and base["task"] != task):
                    raise NotFoundError("未找到生成的文件")
                if base["task"] == task and base["superseded"]:
                    if parent_id:
                        raise ArtifactSuperseded("该生成文件已有新版本，请在最新版本上修改")
                    raise ValueError("该基础产物在本任务中已有更新，请使用最新产物继续填写")
            conn.execute(
                "INSERT INTO artifacts (id,workspace,task,name,path,report) VALUES (?,?,?,?,?,?)",
                (
                    artifact,
                    workspace,
                    task,
                    name,
                    str(path),
                    json.dumps(report, ensure_ascii=False),
                ),
            )
            self._save_extractions(conn, workspace, task, artifact, records)

    def recent_artifacts(self, workspace: str, conversation_id: str):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT a.id,a.name,t.status AS task_status,"
                "json_extract(a.report,'$.kind') AS kind,"
                "json_extract(a.report,'$.template_id') AS template_id,"
                "json_extract(a.report,'$.document_id') AS document_id "
                "FROM artifacts a JOIN tasks t ON t.id=a.task AND t.workspace=a.workspace "
                "WHERE a.workspace=? AND (t.conversation_id=? OR t.id=(SELECT origin_task_id "
                "FROM conversations WHERE workspace=? AND id=?)) "
                f"AND t.status!='recovery_failed' AND NOT {_SUPERSEDED} "
                "ORDER BY a.rowid DESC LIMIT 20",
                (workspace, conversation_id, workspace, conversation_id),
            ).fetchall()
        return [_artifact_metadata(row) for row in rows]

    def search_artifacts(self, workspace: str, query: str, limit: int):
        with self.connect() as conn:
            conn.create_function(
                "report_summary", 1, _searchable_report_summary, deterministic=True
            )
            rows = conn.execute(
                "SELECT a.id,a.name,a.task AS task_id,t.conversation_id,t.status AS task_status,"
                "report_summary(a.report) AS summary "
                "FROM artifacts a JOIN tasks t ON t.id=a.task AND t.workspace=a.workspace "
                "WHERE a.workspace=? AND (instr(casefold(a.name),?)>0 "
                "OR instr(casefold(report_summary(a.report)),?)>0) "
                f"AND t.status!='recovery_failed' AND NOT {_SUPERSEDED} "
                "ORDER BY a.rowid DESC LIMIT ?",
                (workspace, query, query, limit),
            )
            return [_artifact_metadata(row) for row in rows]

    @staticmethod
    def _save_extractions(conn, workspace, task_id, artifact_id, records):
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
                "source_task_id": item.get("source_task_id"),
            }
            if row["source_task_id"] is not None:
                if row["document_id"] != "task_input":
                    raise ValueError("只有指令引用可以指定来源任务")
                if not conn.execute(
                    "SELECT 1 FROM tasks WHERE workspace=? AND id=?",
                    (workspace, row["source_task_id"]),
                ).fetchone():
                    raise NotFoundError("未找到引用的来源任务")
            conn.execute(
                "INSERT INTO extractions "
                "(id,workspace,task_id,artifact_id,record_group,field_name,field_value,"
                "data_type,document_id,document_name,address,quote,source_task_id,pending) "
                "VALUES (:id,:workspace,:task_id,:artifact_id,:record_group,:field_name,"
                ":field_value,:data_type,:document_id,:document_name,:address,:quote,:source_task_id,1)",
                row,
            )

    def extractions(self, workspace: str) -> list[dict]:
        self.workspace(workspace)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,workspace,task_id,artifact_id,record_group,field_name,field_value,"
                "data_type,document_id,document_name,address,quote,source_task_id,created_at "
                "FROM extractions "
                "WHERE workspace=? AND pending=0 ORDER BY rowid DESC",
                (workspace,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_extraction(self, workspace: str, extraction_id: str):
        self.workspace(workspace)
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM extractions WHERE workspace=? AND id=? AND pending=0",
                (workspace, extraction_id),
            )
            if cur.rowcount == 0:
                raise NotFoundError("未找到该提取记录")

    def active_classification(self, workspace: str, document_ids: list[str] | None = None):
        self.workspace(workspace)
        sql = (
            "SELECT id,workspace,status,created_at FROM classifications "
            "WHERE workspace=? AND status IN ('queued','running')"
        )
        params = [workspace]
        if document_ids is not None:
            sql += " AND document_ids=?"
            params.append(json.dumps(sorted(set(document_ids))))
        with self.connect() as conn:
            row = conn.execute(sql + " ORDER BY rowid DESC LIMIT 1", params).fetchone()
        return {**dict(row), "items": [], "error": None} if row else None

    def create_classification(self, workspace: str, document_ids: list[str]) -> dict:
        self.workspace(workspace)
        job_id = uid()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for document_id in set(document_ids):
                if not conn.execute(
                    "SELECT 1 FROM documents d WHERE d.workspace=? AND d.id=? "
                    "AND d.role!='archived' AND NOT EXISTS (SELECT 1 FROM memories m "
                    "WHERE m.workspace=d.workspace AND m.document_id=d.id)",
                    (workspace, document_id),
                ).fetchone():
                    raise NotFoundError("未找到所选的可分类资料")
            conn.execute(
                "INSERT INTO classifications (id,workspace,document_ids) VALUES (?,?,?)",
                (job_id, workspace, json.dumps(sorted(set(document_ids)))),
            )
        return self.classification(workspace, job_id)

    def set_classification(
        self, workspace: str, job_id: str, status: str, items=None, error: str | None = None
    ):
        with self.connect() as conn:
            conn.execute(
                "UPDATE classifications SET status=?, items=?, error=? WHERE workspace=? AND id=?",
                (
                    status,
                    json.dumps(items or [], ensure_ascii=False),
                    error,
                    workspace,
                    job_id,
                ),
            )

    def classification(self, workspace: str, job_id: str) -> dict:
        self.workspace(workspace)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id,workspace,status,items,error,created_at FROM classifications "
                "WHERE workspace=? AND id=?",
                (workspace, job_id),
            ).fetchone()
        if row is None:
            raise NotFoundError("未找到该分类识别任务")
        item = dict(row)
        item["items"] = json.loads(item["items"] or "[]")
        return item

    def complete_classification(self, workspace: str, job_id: str, items: list[dict]):
        """Publish effective document labels and the matching job result atomically."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            job = conn.execute(
                "SELECT 1 FROM classifications WHERE workspace=? AND id=?", (workspace, job_id)
            ).fetchone()
            if job is None:
                raise NotFoundError("未找到该分类识别任务")
            for item in items:
                changed = conn.execute(
                    "UPDATE documents SET doc_type=?,data_types=?,summary=? "
                    "WHERE workspace=? AND id=? AND role!='archived'",
                    (item["doc_type"], json.dumps(item["data_types"], ensure_ascii=False),
                     item["summary"], workspace, item["document_id"]),
                )
                if not changed.rowcount:
                    raise NotFoundError("未找到所选的可分类资料")
            conn.execute(
                "UPDATE classifications SET status='completed',items=?,error=NULL "
                "WHERE workspace=? AND id=?",
                (json.dumps(items, ensure_ascii=False), workspace, job_id),
            )
        for item in items:
            self._invalidate_doc_cache(workspace, item["document_id"])

    def artifact_summaries(self, workspace: str, task_ids: list[str]):
        if not task_ids:
            return []
        slots = ",".join("?" for _ in task_ids)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT a.task,a.id,a.name,t.status AS task_status,"
                "json_extract(a.report,'$.kind') AS kind,"
                "json_extract(a.report,'$.template_id') AS template_id,"
                "json_extract(a.report,'$.document_id') AS document_id,"
                "json_extract(a.report,'$.missing') AS missing,"
                "json_extract(a.report,'$.notices') AS notices,"
                "json_extract(a.report,'$.resolved_this_run') AS resolved_this_run,"
                "coalesce(json_array_length(a.report,'$.resolved_history'),0) "
                "AS resolved_history_count,"
                "coalesce(json_array_length(a.report,'$.notices_history'),0) "
                "AS notices_history_count,"
                "json_extract(a.report,'$.remaining_placeholder_count') AS remaining_count,"
                "json_extract(a.report,'$.unresolved_count') AS unresolved_count,"
                "coalesce(json_array_length(a.report,'$.patches'),"
                "json_array_length(a.report,'$.fields'),0) AS field_count,"
                "coalesce(json_array_length(a.report,'$.operations'),0) AS operation_count,"
                "(SELECT count(DISTINCT json_extract(s.value,'$.document_id')) "
                "FROM json_each(a.report,CASE WHEN json_type(a.report,'$.fields')='array' "
                "THEN '$.fields' ELSE '$.patches' END) f, json_each(f.value,'$.sources') s) "
                "AS source_count FROM artifacts a JOIN tasks t "
                "ON t.workspace=a.workspace AND t.id=a.task "
                f"WHERE a.workspace=? AND a.task IN ({slots}) AND NOT {_SUPERSEDED} "
                "AND t.status!='recovery_failed' ORDER BY a.rowid",
                (workspace, *task_ids),
            ).fetchall()
        return [
            {
                "task": row["task"],
                "id": row["id"],
                "name": row["name"],
                "report": {
                    **partial_artifact_metadata(row["task_status"]),
                    "kind": row["kind"],
                    "template_id": row["template_id"],
                    "document_id": row["document_id"],
                    "missing": json.loads(row["missing"] or "[]"),
                    "notices": json.loads(row["notices"] or "[]"),
                    "field_count": row["field_count"],
                    "source_count": row["source_count"],
                    "operation_count": row["operation_count"],
                    "resolved_this_run": [
                        {key: item[key] for key in ("description", "targets", "task_id", "method")
                         if key in item}
                        for item in json.loads(row["resolved_this_run"] or "[]")
                    ],
                    "resolved_history_count": row["resolved_history_count"],
                    "notices_history_count": row["notices_history_count"],
                    **({"remaining_placeholder_count": row["remaining_count"],
                        "unresolved_count": row["unresolved_count"]}
                       if row["remaining_count"] is not None else {}),
                },
            }
            for row in rows
        ]

    def unchecked_delivery_artifacts(self, workspace: str, task_ids: list[str]):
        if not task_ids:
            return []
        slots = ",".join("?" for _ in task_ids)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT a.id,a.path,a.report FROM artifacts a JOIN tasks t "
                "ON t.workspace=a.workspace AND t.id=a.task "
                f"WHERE a.workspace=? AND a.task IN ({slots}) AND NOT {_SUPERSEDED} "
                "AND t.status!='recovery_failed' "
                "AND coalesce(json_extract(a.report,'$.delivery_scan_version'),0)<1",
                (workspace, *task_ids),
            )]

    def update_delivery_metadata(self, workspace: str, artifact_id: str, report):
        metadata = {key: report[key] for key in (
            "delivery_scan_version", "remaining_placeholders", "remaining_placeholder_count",
            "remaining_placeholders_truncated", "unresolved_count",
        )}
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE artifacts SET report=json_patch(report,?) WHERE workspace=? AND id=?",
                (json.dumps(metadata, ensure_ascii=False), workspace, artifact_id),
            )
            if not changed.rowcount:
                raise NotFoundError("未找到生成的文件")

    def artifacts(self, workspace: str, task: str):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT a.id,a.name,a.report,t.status AS task_status FROM artifacts AS a "
                "JOIN tasks t ON t.workspace=a.workspace AND t.id=a.task "
                f"WHERE a.workspace=? AND a.task=? AND NOT {_SUPERSEDED} "
                "AND t.status!='recovery_failed' ORDER BY a.rowid",
                (workspace, task),
            ).fetchall()
        return [
            {"id": r["id"], "name": r["name"],
             "report": _artifact_report(r["report"], r["task_status"])} for r in rows
        ]

    def artifact(self, workspace: str, artifact: str):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT a.*,t.status AS task_status FROM artifacts a JOIN tasks t "
                "ON t.workspace=a.workspace AND t.id=a.task "
                "WHERE a.workspace=? AND a.id=? AND t.status!='recovery_failed'",
                (workspace, artifact),
            ).fetchone()
        if row is None:
            raise NotFoundError("未找到生成的文件")
        return {**dict(row), "report": json.dumps(
            _artifact_report(row["report"], row["task_status"]), ensure_ascii=False
        )}

    def artifact_versions(self, workspace: str, task: str, artifact: str):
        return self.artifact_version_groups(workspace, {artifact: task})[artifact]

    def artifact_version_groups(self, workspace: str, targets: dict[str, str]):
        if not targets:
            return {}
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT a.id, a.task, a.name, a.report, t.created_at, t.request "
                "FROM artifacts a JOIN tasks t "
                "ON t.workspace=a.workspace AND t.id=a.task "
                "WHERE a.workspace=? AND t.status!='recovery_failed' ORDER BY a.rowid",
                (workspace,),
            ).fetchall()
        nodes = [_version_entry(row) for row in rows]
        by_id = {node["id"]: node for node in nodes}
        roots = {}
        groups = {}

        def root_of(key):
            path = set()
            while key not in roots:
                path.add(key)
                node = by_id[key]
                parent = node["parent_id"]
                if parent not in by_id or parent in path:
                    if parent not in by_id:
                        node["parent_id"] = None
                    break
                key = parent
            root = roots.get(key, key)
            roots.update(dict.fromkeys(path, root))
            return root

        for node in nodes:
            groups.setdefault(root_of(node["id"]), []).append(node)
        result = {}
        for artifact, task in targets.items():
            target = by_id.get(artifact)
            if target is None or target["task_id"] != task:
                raise NotFoundError("未找到生成的文件")
            result[artifact] = groups[roots[artifact]]
        return result

    def _assert_annotation_target(self, conn, workspace: str, target_kind: str, target_id: str):
        if target_kind == "document":
            row = conn.execute(
                "SELECT 1 FROM documents WHERE workspace=? AND id=? AND role!='archived'",
                (workspace, target_id),
            ).fetchone()
            if row is None:
                raise NotFoundError("未找到该文档")
        elif target_kind == "artifact":
            row = conn.execute(
                "SELECT 1 FROM artifacts a JOIN tasks t ON t.workspace=a.workspace AND t.id=a.task "
                "WHERE a.workspace=? AND a.id=? AND t.status!='recovery_failed'",
                (workspace, target_id),
            ).fetchone()
            if row is None:
                raise NotFoundError("未找到生成的文件")
        else:
            raise ValueError("target_kind 仅支持 document 或 artifact")

    @staticmethod
    def _annotation_row(row) -> dict:
        item = dict(row)
        raw_bbox = item.get("bbox") or ""
        if isinstance(raw_bbox, str) and raw_bbox.strip():
            try:
                item["bbox"] = json.loads(raw_bbox)
            except json.JSONDecodeError:
                item["bbox"] = None
        else:
            item["bbox"] = None
        return item

    @staticmethod
    def _normalize_bbox(bbox: dict | None) -> dict | None:
        if bbox is None:
            return None
        try:
            x = float(bbox["x"])
            y = float(bbox["y"])
            w = float(bbox["w"])
            h = float(bbox["h"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("框选区域坐标格式无效") from exc
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            raise ValueError("框选区域坐标需在 0 到 1 之间")
        return {
            "x": round(x, 4),
            "y": round(y, 4),
            "w": round(min(w, 1.0 - x), 4),
            "h": round(min(h, 1.0 - y), 4),
        }

    def annotations(self, workspace: str, target_kind: str, target_id: str) -> list[dict]:
        self.workspace(workspace)
        with self.connect() as conn:
            self._assert_annotation_target(conn, workspace, target_kind, target_id)
            rows = conn.execute(
                "SELECT id,workspace,target_kind,target_id,address,page,bbox,quote,content,"
                "author,color,status,created_at "
                "FROM annotations WHERE workspace=? AND target_kind=? AND target_id=? "
                "ORDER BY rowid",
                (workspace, target_kind, target_id),
            ).fetchall()
        return [self._annotation_row(r) for r in rows]

    def annotations_by_ids(self, workspace: str, annotation_ids: list[str]) -> list[dict]:
        self.workspace(workspace)
        clean_ids = [aid for aid in dict.fromkeys(annotation_ids) if aid]
        if not clean_ids:
            return []
        placeholders = ",".join("?" for _ in clean_ids)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,workspace,target_kind,target_id,address,page,bbox,quote,content,"
                f"author,color,status,created_at FROM annotations WHERE workspace=? "
                f"AND id IN ({placeholders})",
                [workspace, *clean_ids],
            ).fetchall()
        by_id = {row["id"]: self._annotation_row(row) for row in rows}
        return [by_id[aid] for aid in clean_ids if aid in by_id]

    def annotations_for_targets(
        self,
        workspace: str,
        target_ids: list[str],
        *,
        open_only: bool = False,
        limit: int = 20,
    ) -> list[dict]:
        self.workspace(workspace)
        clean_ids = [tid for tid in dict.fromkeys(target_ids) if tid]
        if not clean_ids:
            return []
        placeholders = ",".join("?" for _ in clean_ids)
        status_clause = "AND status='open' " if open_only else ""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,workspace,target_kind,target_id,address,page,bbox,quote,content,"
                f"author,color,status,created_at FROM annotations WHERE workspace=? "
                f"AND target_id IN ({placeholders}) {status_clause}"
                "ORDER BY created_at DESC LIMIT ?",
                [workspace, *clean_ids, max(1, min(limit, 50))],
            ).fetchall()
        return [self._annotation_row(row) for row in rows]

    def add_annotation(
        self,
        workspace: str,
        target_kind: str,
        target_id: str,
        address: str,
        content: str,
        *,
        page: int | None = None,
        bbox: dict | None = None,
        quote: str = "",
        author: str = "用户",
        color: str = "amber",
    ) -> dict:
        self.workspace(workspace)
        normalized_bbox = self._normalize_bbox(bbox)
        clean_address = address.strip()
        if not clean_address and page is not None:
            clean_address = f"page:{page}"
        clean_content = content.strip()
        if not clean_address or not clean_content:
            raise ValueError("批注位置与内容不能为空")
        if color not in {"amber", "blue", "green", "rose"}:
            raise ValueError("批注颜色仅支持 amber、blue、green、rose")
        annotation_id = uid()
        bbox_json = json.dumps(normalized_bbox, ensure_ascii=False) if normalized_bbox else ""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._assert_annotation_target(conn, workspace, target_kind, target_id)
            conn.execute(
                "INSERT INTO annotations "
                "(id,workspace,target_kind,target_id,address,page,bbox,quote,content,"
                "author,color,status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    annotation_id,
                    workspace,
                    target_kind,
                    target_id,
                    clean_address[:256],
                    page,
                    bbox_json,
                    quote.strip()[:1000],
                    clean_content[:4000],
                    (author.strip() or "用户")[:40],
                    color,
                    "open",
                ),
            )
            row = conn.execute(
                "SELECT id,workspace,target_kind,target_id,address,page,bbox,quote,content,"
                "author,color,status,created_at FROM annotations WHERE workspace=? AND id=?",
                (workspace, annotation_id),
            ).fetchone()
        return self._annotation_row(row)

    def update_annotation(
        self,
        workspace: str,
        annotation_id: str,
        *,
        content: str | None = None,
        status: str | None = None,
        color: str | None = None,
    ) -> dict:
        self.workspace(workspace)
        updates = []
        params: list = []
        if content is not None:
            clean = content.strip()
            if not clean:
                raise ValueError("批注内容不能为空")
            updates.append("content=?")
            params.append(clean[:4000])
        if status is not None:
            if status not in {"open", "resolved"}:
                raise ValueError("批注状态仅支持 open 或 resolved")
            updates.append("status=?")
            params.append(status)
        if color is not None:
            if color not in {"amber", "blue", "green", "rose"}:
                raise ValueError("批注颜色仅支持 amber、blue、green、rose")
            updates.append("color=?")
            params.append(color)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id FROM annotations WHERE workspace=? AND id=?",
                (workspace, annotation_id),
            ).fetchone()
            if row is None:
                raise NotFoundError("未找到该批注")
            if updates:
                conn.execute(
                    f"UPDATE annotations SET {','.join(updates)} WHERE workspace=? AND id=?",
                    [*params, workspace, annotation_id],
                )
            updated = conn.execute(
                "SELECT id,workspace,target_kind,target_id,address,page,bbox,quote,content,"
                "author,color,status,created_at FROM annotations WHERE workspace=? AND id=?",
                (workspace, annotation_id),
            ).fetchone()
        return self._annotation_row(updated)

    def delete_annotation(self, workspace: str, annotation_id: str) -> None:
        self.workspace(workspace)
        with self.connect() as conn:
            deleted = conn.execute(
                "DELETE FROM annotations WHERE workspace=? AND id=?",
                (workspace, annotation_id),
            )
            if not deleted.rowcount:
                raise NotFoundError("未找到该批注")
