import json
import re
from pathlib import Path

from folio.errors import ConversationBusy, NotFoundError
from folio.storage.common import uid


def _search_tokens(text: str) -> str:
    # Padding lets the trigram tokenizer index one- and two-character terms, too.
    return " " + " ".join(text.casefold()) + " "


def _fts_phrase(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def fill_reference(request: str):
    return re.fullmatch(
        r"\s*(?:请\s*)?(?:帮我\s*)?(?:智能\s*)?(?:填写|填充|填表|填一下|填好)\s*"
        r"([^，,。；;！!？?\r\n]{0,150})[。！!\s]*",
        request,
    )


def _file_key(name: str) -> str:
    return re.sub(r"[\W_]+", "", name.casefold())


def index_source(conn, workspace, document, blocks):
    first_id = conn.execute("SELECT coalesce(max(id),0)+1 FROM search_blocks").fetchone()[0]
    rows = [
        (first_id + i, document, i, block["address"], block["text"])
        for i, block in enumerate(blocks)
        if block["text"]
    ]
    conn.executemany("INSERT INTO search_blocks VALUES (?,?,?,?,?)", rows)
    conn.executemany(
        "INSERT INTO search_fts (rowid,scope,tokens) VALUES (?,?,?)",
        ((row[0], workspace, _search_tokens(row[4])) for row in rows),
    )


class DocumentRecords:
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

    def document(self, workspace: str, document: str, *, with_blocks: bool = True):
        columns = "*" if with_blocks else "id,workspace,name,role,path"
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {columns} FROM documents WHERE workspace=? AND id=?", (workspace, document)
            ).fetchone()
        if row is None:
            raise NotFoundError("未找到该文档")
        item = dict(row)
        if with_blocks:
            item["blocks"] = json.loads(item["blocks"])
            try:
                item["data_types"] = json.loads(item.get("data_types") or "[]")
            except json.JSONDecodeError:
                item["data_types"] = []
        return item

    def archive_document(self, workspace: str, document: str):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT role FROM documents WHERE workspace=? AND id=?", (workspace, document)
            ).fetchone()
            if row is None:
                raise NotFoundError("未找到该文档")
            if row["role"] == "archived":
                return
            if conn.execute(
                "SELECT 1 FROM tasks WHERE workspace=? AND status IN ('queued','running') LIMIT 1",
                (workspace,),
            ).fetchone():
                raise ConversationBusy("当前有任务在使用资料库，请等任务结束后再删除")
            if conn.execute(
                "SELECT 1 FROM memories WHERE workspace=? AND document_id=?", (workspace, document)
            ).fetchone():
                raise ValueError("该文档属于常用信息，请在常用信息中管理")
            conn.execute(
                "UPDATE documents SET role='archived' WHERE workspace=? AND id=?",
                (workspace, document),
            )
            conn.execute(
                "UPDATE conversations SET template_id=NULL WHERE workspace=? AND template_id=?",
                (workspace, document),
            )

    def search_sources(self, workspace: str, terms: list[str], limit: int):
        if not terms:
            return []
        scope = _fts_phrase(workspace)
        candidates = {}
        with self.connect() as conn:
            for term in terms:
                phrase = _fts_phrase(_search_tokens(term))
                rows = conn.execute(
                    "SELECT b.id,d.id AS document_id,d.name,b.address,b.text "
                    "FROM search_fts JOIN search_blocks b ON b.id=search_fts.rowid "
                    "JOIN documents d ON d.id=b.document_id "
                    "WHERE search_fts MATCH ? AND d.workspace=? AND d.role='source' LIMIT ?",
                    (f"scope:{scope} AND tokens:{phrase}", workspace, limit * 2),
                )
                candidates.update((row["id"], row) for row in rows)
        results = []
        for row in candidates.values():
            item = dict(row)
            item.pop("id")
            text = item["text"].casefold()
            results.append({**item, "score": sum(term in text for term in terms)})
        return sorted(results, key=lambda hit: hit["score"], reverse=True)[:limit]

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
                if role == "source":
                    index_source(conn, workspace, document, blocks)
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

    def named_fill_targets(self, workspace: str, request: str) -> list[str]:
        match = fill_reference(request)
        if not match:
            return []
        documents = self.documents(workspace)
        reference = match[1].strip()
        whole = self._match_fill_target(documents, reference)
        if whole:
            return whole
        parts = re.split(r"、|以及|和|与", reference)
        if len(parts) <= 1:
            return []
        choices = [self._match_fill_target(documents, part) for part in parts]
        return list(dict.fromkeys(choice[0] for choice in choices)) if all(choices) else []

    @staticmethod
    def _match_fill_target(documents, reference):
        target = reference.strip(' 《》“”"')
        suffix = re.search(r"\.?(docx|xlsx|txt|md)\s*$", target, re.IGNORECASE)
        if suffix:
            target = target[: suffix.start()]
        fragments = [
            part for item in re.split(r"这个|那个|这份|那份", target) if (part := _file_key(item))
        ]
        target = re.sub(r"^(?:这份|那份|这个|那个|一下)\s*|\s*(?:这份|那份|这个|那个)$", "", target)
        key = _file_key(target)
        if len(key) < 3 or key in {"待填表格", "当前表格", "这张表格"}:
            return []
        matches = []
        exact = []
        partial = []
        parts = re.findall(r"[a-z0-9]+|[^\W\da-z_]+", key)
        ordered = re.compile(".*".join(map(re.escape, parts))) if len(parts) > 1 else None
        for doc in documents:
            path = Path(doc["name"])
            if path.suffix.lower() not in {".docx", ".xlsx", ".txt", ".md"}:
                continue
            if suffix and path.suffix.lower()[1:] != suffix[1].lower():
                continue
            name = _file_key(path.stem)
            if key in name or (len(fragments) > 1 and all(part in name for part in fragments)):
                matches.append(doc["id"])
                if key == name:
                    exact.append(doc["id"])
            elif ordered and ordered.search(name):
                partial.append(doc["id"])
        choices = exact or matches or partial
        return choices if len(choices) == 1 else []
