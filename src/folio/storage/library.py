import json
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from typing import BinaryIO

from folio.documents.xlsx_display import searchable_block_text
from folio.errors import ConversationBusy, NotFoundError
from folio.storage.common import uid

_NOT_MEMORY_DOCUMENT = (
    "NOT EXISTS (SELECT 1 FROM memories m WHERE m.workspace=d.workspace AND m.document_id=d.id)"
)


def _search_tokens(text: str) -> str:
    # Padding lets the trigram tokenizer index one- and two-character terms, too.
    return " " + " ".join(text.casefold()) + " "


def _fts_phrase(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def index_source(conn, workspace, document, blocks):
    first_id = conn.execute("SELECT coalesce(max(id),0)+1 FROM search_blocks").fetchone()[0]
    rows = [
        (first_id + i, document, i, block["address"], block["text"], searchable_block_text(block))
        for i, block in enumerate(blocks)
        if block["text"]
    ]
    conn.executemany(
        "INSERT INTO search_blocks(id,document_id,ordinal,address,text,search_text) "
        "VALUES (?,?,?,?,?,?)", rows,
    )
    conn.executemany(
        "INSERT INTO search_fts (rowid,scope,tokens) VALUES (?,?,?)",
        ((row[0], workspace, _search_tokens(row[5])) for row in rows),
    )


def replace_source_index(conn, workspace, document, blocks):
    rows = conn.execute(
        "SELECT b.id,b.text,b.search_text FROM search_blocks b "
        "JOIN documents d ON d.id=b.document_id "
        "WHERE d.workspace=? AND d.id=?", (workspace, document),
    ).fetchall()
    conn.executemany(
        "INSERT INTO search_fts(search_fts,rowid,scope,tokens) VALUES ('delete',?,?,?)",
        ((row["id"], workspace, _search_tokens(row["search_text"] or row["text"])) for row in rows),
    )
    conn.execute(
        "DELETE FROM search_blocks WHERE document_id IN "
        "(SELECT id FROM documents WHERE workspace=? AND id=?)", (workspace, document),
    )
    index_source(conn, workspace, document, blocks)


class DocumentRecords:
    def documents(self, workspace: str, *, include_memory_documents: bool = True):
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id,name,role,doc_type,data_types,summary FROM documents d "
                f"WHERE workspace=? AND role!='archived' AND (? OR {_NOT_MEMORY_DOCUMENT}) "
                "ORDER BY rowid",
                (workspace, include_memory_documents),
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

    def _invalidate_doc_cache(self, workspace: str, document: str):
        with self._blocks_cache_lock:
            self._blocks_cache.pop((workspace, document), None)

    def document(self, workspace: str, document: str, *, with_blocks: bool = True):
        if with_blocks:
            key = (workspace, document)
            with self._blocks_cache_lock:
                cached = self._blocks_cache.get(key)
                if cached is not None:
                    self._blocks_cache.move_to_end(key)
                    return {**cached}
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
            with self._blocks_cache_lock:
                self._blocks_cache[key] = item
                self._blocks_cache.move_to_end(key)
                while len(self._blocks_cache) > 8:
                    self._blocks_cache.popitem(last=False)
            return {**item}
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
                "SELECT 1 FROM classifications c,json_each(c.document_ids) selected "
                "WHERE c.workspace=? AND c.status IN ('queued','running') "
                "AND selected.value=? LIMIT 1", (workspace, document),
            ).fetchone():
                raise ConversationBusy("该资料正在分类，请等分类结束后再删除")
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
        self._invalidate_doc_cache(workspace, document)

    def search_sources(
        self, workspace: str, terms: list[str], limit: int, *, include_memory_documents: bool = True
    ):
        if not terms:
            return []
        scope = _fts_phrase(workspace)
        candidates = {}
        query_sql = (
            "SELECT b.id,d.id AS document_id,d.name,b.ordinal AS offset,b.address,b.text,"
            "b.search_text "
            "FROM search_fts JOIN search_blocks b ON b.id=search_fts.rowid "
            "JOIN documents d ON d.id=b.document_id "
            "WHERE search_fts MATCH ? AND d.workspace=? AND d.role='source' "
            f"AND (? OR {_NOT_MEMORY_DOCUMENT}) LIMIT ?"
        )
        with self.connect() as conn:
            # Prefer rows matching ALL terms together before falling back to single-term hits.
            if 2 <= len(terms) <= 8:
                conjunction = " AND ".join(
                    f"tokens:{_fts_phrase(_search_tokens(term))}" for term in terms
                )
                rows = conn.execute(
                    query_sql,
                    (
                        f"scope:{scope} AND {conjunction}",
                        workspace,
                        include_memory_documents,
                        limit * 2,
                    ),
                )
                candidates.update((row["id"], row) for row in rows)
            if len(candidates) < limit:
                for term in terms:
                    phrase = _fts_phrase(_search_tokens(term))
                    rows = conn.execute(
                        query_sql,
                        (
                            f"scope:{scope} AND tokens:{phrase}",
                            workspace,
                            include_memory_documents,
                            limit * 2,
                        ),
                    )
                    candidates.update((row["id"], row) for row in rows)
        results = []
        for row in candidates.values():
            item = dict(row)
            item.pop("id")
            text = (item.pop("search_text") or item["text"]).casefold()
            results.append({**item, "score": sum(term in text for term in terms)})
        return sorted(results, key=lambda hit: hit["score"], reverse=True)[:limit]

    def add_document(
        self, workspace: str, name: str, role: str, content: bytes | BinaryIO,
        *, operation_id: str | None = None,
    ):
        if operation_id is not None:
            if not operation_id.strip() or len(operation_id) > 200:
                raise ValueError("上传操作标识须为 1 至 200 个字符")
            return self.add_document_once(workspace, name, role, content, operation_id)[0]
        with self._document_transaction(workspace, name, role, content) as (_, document):
            return document

    def add_document_once(
        self, workspace: str, name: str, role: str, content: bytes | BinaryIO, operation_id: str,
        *, reuse_existing_name: bool = False, restore_archived: bool = False,
    ):
        """Parse outside write transactions; atomically commit a receipt and its document."""
        self.workspace(workspace)
        digest = sha256(json.dumps([name, role], ensure_ascii=False).encode("utf-8") + b"\0")
        if isinstance(content, bytes):
            digest.update(content)
        else:
            content.seek(0)
            while chunk := content.read(1024 * 1024):
                digest.update(chunk)
            content.seek(0)
        fingerprint = digest.hexdigest()

        def replay(conn):
            old = conn.execute(
                "SELECT o.fingerprint,o.response,d.role FROM document_operations o "
                "LEFT JOIN documents d ON d.workspace=o.workspace AND d.id=o.document_id "
                "WHERE o.workspace=? AND o.operation_id=?", (workspace, operation_id),
            ).fetchone()
            if old:
                if old["fingerprint"] != fingerprint and not reuse_existing_name:
                    raise ValueError("该上传操作标识已经用于其他文件，请重新选择文件")
                if not restore_archived or old["role"] == role:
                    return json.loads(old["response"])
            if reuse_existing_name:
                existing = conn.execute(
                    "SELECT id,blocks,doc_type,data_types,summary FROM documents "
                    "WHERE workspace=? AND name=? AND role=? ORDER BY rowid LIMIT 1",
                    (workspace, name, role),
                ).fetchone()
                if existing:
                    document = {
                        "id": existing["id"], "name": name, "role": role,
                        "block_count": len(json.loads(existing["blocks"])),
                        "doc_type": existing["doc_type"],
                        "data_types": json.loads(existing["data_types"]),
                        "summary": existing["summary"],
                    }
                    self._save_document_operation(
                        conn, workspace, operation_id, fingerprint, document
                    )
                    return document
            return None

        # Fast replay does not open or parse the file. Restoration is an explicit import option,
        # never a side effect of retrying an ordinary upload operation.
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if existing := replay(conn):
                return existing, False
        with self._prepared_document(workspace, name, role, content) as prepared:
            with self.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                if existing := replay(conn):
                    return existing, False
                self._insert_prepared_document(conn, workspace, prepared)
                document = prepared["response"]
                self._save_document_operation(conn, workspace, operation_id, fingerprint, document)
            prepared["committed"] = True
            return document, True

    @staticmethod
    def _save_document_operation(conn, workspace, operation_id, fingerprint, document):
        conn.execute(
            "INSERT INTO document_operations VALUES (?,?,?,?,?) "
            "ON CONFLICT(workspace,operation_id) DO UPDATE SET "
            "fingerprint=excluded.fingerprint,document_id=excluded.document_id,"
            "response=excluded.response",
            (workspace, operation_id, fingerprint, document["id"],
             json.dumps(document, ensure_ascii=False)),
        )

    @contextmanager
    def _prepared_document(self, workspace: str, name: str, role: str, content: bytes | BinaryIO):
        from folio.documents import TEMPLATE_FORMATS, parse
        from folio.documents.metadata import structural_metadata

        self.workspace(workspace)
        suffix = Path(name).suffix.lower()
        if role == "template" and suffix not in TEMPLATE_FORMATS:
            raise ValueError("待填表格仅支持 .docx、.xlsx 格式")
        document = uid()
        directory = self.root / workspace / "documents"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (document + suffix)
        prepared = {"committed": False}
        try:
            with self.connect() as conn:
                conn.execute(
                    "INSERT INTO pending_document_imports VALUES (?,?,?)",
                    (workspace, document, str(path)),
                )
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                content.seek(0)
                with path.open("wb") as output:
                    copyfileobj(content, output, length=1024 * 1024)
            blocks = parse(path)
            meta = structural_metadata(name, role, blocks)
            prepared.update({
                "path": path, "blocks": blocks,
                "response": {
                    "id": document, "name": name, "role": role,
                    "block_count": len(blocks), **meta,
                },
                "row": (
                    document, workspace, name, role, str(path),
                    json.dumps(blocks, ensure_ascii=False), meta["doc_type"],
                    json.dumps(meta["data_types"], ensure_ascii=False), meta["summary"],
                ),
            })
            yield prepared
        finally:
            if not prepared["committed"]:
                with self.connect() as conn:
                    registered = conn.execute(
                        "SELECT path FROM documents WHERE workspace=? AND id=?",
                        (workspace, document),
                    ).fetchone()
                if registered is None or registered["path"] != str(path):
                    path.unlink(missing_ok=True)
                with self.connect() as conn:
                    conn.execute(
                        "DELETE FROM pending_document_imports WHERE workspace=? AND document_id=?",
                        (workspace, document),
                    )

    @staticmethod
    def _insert_prepared_document(conn, workspace, prepared):
        conn.execute(
            "INSERT INTO documents "
            "(id,workspace,name,role,path,blocks,doc_type,data_types,summary) "
            "VALUES (?,?,?,?,?,?,?,?,?)", prepared["row"],
        )
        document = prepared["response"]
        if document["role"] == "source":
            index_source(conn, workspace, document["id"], prepared["blocks"])
        conn.execute(
            "DELETE FROM pending_document_imports WHERE workspace=? AND document_id=?",
            (workspace, document["id"]),
        )

    @contextmanager
    def _document_transaction(
        self, workspace: str, name: str, role: str, content: bytes | BinaryIO
    ):
        with self._prepared_document(workspace, name, role, content) as prepared:
            with self.connect() as conn:
                self._insert_prepared_document(conn, workspace, prepared)
                yield conn, prepared["response"]
            prepared["committed"] = True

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
        self._invalidate_doc_cache(workspace, document_id)

    def update_document_role(self, workspace: str, document_id: str, role: str) -> dict:
        from folio.documents import TEMPLATE_FORMATS

        self.workspace(workspace)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id,name,role,blocks,doc_type,data_types,summary "
                "FROM documents WHERE workspace=? AND id=? AND role!='archived'",
                (workspace, document_id),
            ).fetchone()
            if row is None:
                raise NotFoundError("未找到该文件")
            if role == "template" and Path(row["name"]).suffix.lower() not in TEMPLATE_FORMATS:
                raise ValueError("仅 .docx 和 .xlsx 文件可设为待填表格")
            if row["role"] != role:
                conn.execute(
                    "UPDATE documents SET role=? WHERE workspace=? AND id=?",
                    (role, workspace, document_id),
                )
                if role == "source" and not conn.execute(
                    "SELECT 1 FROM search_blocks WHERE document_id=? LIMIT 1",
                    (document_id,),
                ).fetchone():
                    index_source(conn, workspace, document_id, json.loads(row["blocks"]))
        self._invalidate_doc_cache(workspace, document_id)
        try:
            data_types = json.loads(row["data_types"] or "[]")
        except json.JSONDecodeError:
            data_types = []
        return {
            "id": row["id"],
            "name": row["name"],
            "role": role,
            "doc_type": row["doc_type"],
            "data_types": data_types,
            "summary": row["summary"],
        }
