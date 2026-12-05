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
            parent_id = report.get("parent_artifact_id")
            if base_id := parent_id or report.get("base_artifact_id"):
                # Serialize competing continuations before publishing a new artifact.
                conn.execute("BEGIN IMMEDIATE")
                base = conn.execute(
                    f"SELECT {_SUPERSEDED} AS superseded FROM artifacts AS a "
                    "WHERE a.id=? AND a.workspace=? AND a.task=?",
                    (base_id, workspace, task),
                ).fetchone()
                if parent_id and base is None:
                    raise NotFoundError("未找到生成的文件")
                if base is not None and base["superseded"]:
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
                "SELECT a.id,a.name,json_extract(a.report,'$.kind') AS kind,"
                "json_extract(a.report,'$.template_id') AS template_id "
                "FROM artifacts a JOIN tasks t ON t.id=a.task AND t.workspace=a.workspace "
                "WHERE a.workspace=? AND t.conversation_id=? "
                f"AND NOT {_SUPERSEDED} ORDER BY a.rowid DESC LIMIT 20",
                (workspace, conversation_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def search_artifacts(self, workspace: str, query: str, limit: int):
        with self.connect() as conn:
            conn.create_function(
                "report_summary", 1, _searchable_report_summary, deterministic=True
            )
            rows = conn.execute(
                "SELECT a.id,a.name,a.task AS task_id,t.conversation_id,"
                "report_summary(a.report) AS summary "
                "FROM artifacts a JOIN tasks t ON t.id=a.task AND t.workspace=a.workspace "
                "WHERE a.workspace=? AND (instr(casefold(a.name),?)>0 "
                "OR instr(casefold(report_summary(a.report)),?)>0) "
                f"AND NOT {_SUPERSEDED} ORDER BY a.rowid DESC LIMIT ?",
                (workspace, query, query, limit),
            )
            return [dict(row) for row in rows]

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
            }
            conn.execute(
                "INSERT INTO extractions "
                "(id,workspace,task_id,artifact_id,record_group,field_name,field_value,"
                "data_type,document_id,document_name,address,quote) "
                "VALUES (:id,:workspace,:task_id,:artifact_id,:record_group,:field_name,"
                ":field_value,:data_type,:document_id,:document_name,:address,:quote)",
                row,
            )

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
                raise NotFoundError("未找到该提取记录")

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
            raise NotFoundError("未找到该分类识别任务")
        item = dict(row)
        item["items"] = json.loads(item["items"] or "[]")
        return item

    def artifacts(self, workspace: str, task: str):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT a.id,a.name,a.report FROM artifacts AS a "
                f"WHERE a.workspace=? AND a.task=? AND NOT {_SUPERSEDED} ORDER BY a.rowid",
                (workspace, task),
            ).fetchall()
        return [{**dict(r), "report": json.loads(r["report"])} for r in rows]

    def artifact(self, workspace: str, artifact: str):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE workspace=? AND id=?", (workspace, artifact)
            ).fetchone()
        if row is None:
            raise NotFoundError("未找到生成的文件")
        return dict(row)

    def artifact_versions(self, workspace: str, task: str, artifact: str):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, name, json_extract(report,'$.parent_artifact_id') AS parent "
                "FROM artifacts WHERE workspace=? AND task=?",
                (workspace, task),
            ).fetchall()
        by_id = {row["id"]: row for row in rows}
        by_parent = {row["parent"]: row["id"] for row in rows if row["parent"]}
        current = artifact
        if current not in by_id:
            raise NotFoundError("未找到生成的文件")
        while by_id[current]["parent"] in by_id:
            current = by_id[current]["parent"]
        versions = []
        while current is not None:
            versions.append({"id": current, "name": by_id[current]["name"]})
            current = by_parent.get(current)
        return versions
