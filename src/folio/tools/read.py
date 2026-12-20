import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from folio.documents import TEMPLATE_FORMATS, form_structure
from folio.documents.artifact_read import artifact_blocks
from folio.documents.diff import diff_documents
from folio.documents.xlsx_read import xlsx_source_structure
from folio.errors import NotFoundError
from folio.tools.search import search_sources
from folio.tools.vision import vision_read_file

MAX_SOURCE_PREVIEW_CHARS = 12_000
MAX_SOURCE_PREVIEW_DOC_CHARS = 4_000
MAX_SOURCE_PREVIEW_DOC_BLOCKS = 60
MAX_SOURCE_PREVIEW_DOCS = 8


@lru_cache(maxsize=64)
def _cached_form_structure(path_str: str, mtime_ns: int, size: int) -> dict:
    return form_structure(Path(path_str))


def _form_structure_cached(path: Path) -> dict:
    stat = path.stat()
    return copy.deepcopy(_cached_form_structure(str(path), stat.st_mtime_ns, stat.st_size))


def clamp_read_limit(limit: int) -> int:
    return max(1, min(100, limit))


def _is_notable_cell(cell: dict) -> bool:
    return bool(
        cell.get("format_notice")
        or cell.get("formula_notice")
        or cell.get("cell_type") in {"f", "array_result"}
        or (
            cell.get("raw_value") is not None
            and str(cell["raw_value"]) != cell.get("display_text", "")
        )
    )


def _trim_block_for_read(block: dict) -> dict:
    """Keep compact Excel row payloads concise while preserving formatted/formula cell metadata."""
    cells = block.get("cells")
    if not cells:
        return block
    notable = [cell for cell in cells if _is_notable_cell(cell)]
    if notable:
        return {"address": block["address"], "text": block["text"], "cells": notable}
    return {"address": block["address"], "text": block["text"]}


def _trim_block_for_preview(block: dict) -> dict:
    """Trim ordinary single-cell Excel metadata in context previews while keeping notable cells."""
    if block.get("cells"):
        return _trim_block_for_read(block)
    if "display_text" in block and not _is_notable_cell(block):
        return {"address": block["address"], "text": block["text"]}
    return block


def _artifact_structure(store, workspace, path, report):
    original = None
    allow_append = True
    written = frozenset()
    if report.get("kind") == "template_fill":
        written = {patch["address"] for patch in report.get("patches", [])}
        if path.suffix == ".docx":
            allow_append = False
            if template_id := report.get("template_id"):
                try:
                    template = store.document(workspace, template_id, with_blocks=False)
                except NotFoundError:
                    pass
                else:
                    template_path = Path(template["path"])
                    if template_path.is_file():
                        original = template_path
                        allow_append = True
    return form_structure(
        path,
        append_starts=(report.get("validation") or {}).get("append_start"),
        original=original,
        written_addresses=written,
        allow_append=allow_append,
        slot_patches=report.get("patches", ()),
    )


class ReadOperations:
    def read(
        self,
        document_id: str,
        offset: int = 0,
        limit: int = 60,
        *,
        kind: Literal["document", "artifact"] = "document",
        include_structure: bool = False,
        compare_to_id: str | None = None,
        compare_to_kind: Literal["document", "artifact"] = "document",
        vision: bool = False,
        vision_page: int = 1,
        vision_prompt: str = "",
    ):
        if offset < 0:
            raise ValueError("offset 须大于或等于 0")
        limit = clamp_read_limit(limit)
        cache = getattr(self, "_read_cache", None)
        cache_key = (
            (document_id, offset, limit, include_structure)
            if kind == "document" and not vision and not compare_to_id
            else None
        )
        if cache is not None and cache_key is not None and cache_key in cache:
            return {
                "id": document_id,
                "offset": offset,
                "cached": True,
                "notice": "该文档此区间本轮已读取过，请直接复用上文内容，勿重复读取。",
            }
        if kind == "artifact":
            artifact = self.store.artifact(self.workspace, document_id)
            path = Path(artifact["path"])
            name = artifact["name"]
            report = json.loads(artifact["report"])
            blocks = artifact_blocks(path, report)
            result = {
                "name": name,
                "report": report,
                "total": len(blocks),
                "blocks": blocks[offset : offset + limit],
            }
            if include_structure:
                result["structure"] = _artifact_structure(self.store, self.workspace, path, report)
            counts = {}
            for key in ("patches", "fields", "operations"):
                if isinstance(report.get(key), list):
                    counts[key] = len(report[key])
                    report[key] = report[key][offset : offset + limit]
            if counts:
                result["report_totals"] = counts
            payload = {"id": document_id, "offset": offset, **result}
        else:
            doc = self.store.document(self.workspace, document_id)
            path = Path(doc["path"])
            name = doc["name"]
            page = [
                _trim_block_for_read(block) for block in doc["blocks"][offset : offset + limit]
            ]
            payload = {
                "id": doc["id"],
                "name": name,
                "role": doc["role"],
                "doc_type": doc.get("doc_type", ""),
                "summary": doc.get("summary", ""),
                "total": len(doc["blocks"]),
                "offset": offset,
                "blocks": page,
            }
            if include_structure:
                if doc["role"] == "source" and path.suffix.lower() == ".xlsx":
                    payload["structure"] = {"sheets": xlsx_source_structure(doc["blocks"])}
                else:
                    payload["structure"] = _form_structure_cached(path)

        if compare_to_id:
            if compare_to_kind == "artifact":
                other = self.store.artifact(self.workspace, compare_to_id)
            else:
                other = self.store.document(self.workspace, compare_to_id, with_blocks=False)
                if other["role"] == "archived":
                    raise ValueError(f"无法对比已归档文档：{other['name']}")
            payload["diff"] = diff_documents(
                path, Path(other["path"]), label_a=name, label_b=other["name"]
            )
        if vision:
            payload["vision"] = vision_read_file(
                getattr(self, "vision_model", None),
                path,
                self.store.root / self.workspace / "render_cache",
                page=vision_page,
                prompt=vision_prompt,
            )
        if offset == 0:
            anns = self.store.annotations(self.workspace, kind, document_id)
            if anns:
                payload["annotations"] = [
                    {
                        key: item[key]
                        for key in ("id", "page", "address", "content", "status", "bbox")
                        if key in item
                    }
                    for item in anns[:20]
                ]
        if cache is not None and cache_key is not None:
            cache.add(cache_key)
        return payload

    def search(self, queries: list[str], limit: int = 20):
        return search_sources(self.store, self.workspace, queries, limit)

    def recall_session(
        self,
        conversation_id: str,
        *,
        include_artifacts: bool = True,
        include_documents: bool = True,
    ):
        return self.store.session_bundle(
            self.workspace,
            conversation_id,
            include_artifacts=include_artifacts,
            include_documents=include_documents,
        )

    def task_context(
        self,
        template_id: str | None,
        conversation_id: str | None,
        *,
        supplementary_document_ids: list[str] | None = None,
    ):
        documents = self.store.documents(self.workspace)
        context = {"documents": documents[:50]}
        if len(documents) > 50:
            context["remaining_documents"] = len(documents) - 50
        if template_id:
            context["selected_form_id"] = template_id
            try:
                doc = self.store.document(self.workspace, template_id)
            except NotFoundError:
                doc = None
            if doc is not None and doc["role"] != "archived":
                path = Path(doc["path"])
                if path.suffix.lower() in TEMPLATE_FORMATS and path.is_file():
                    context["selected_form_structure"] = _form_structure_cached(path)
                    if len(doc["blocks"]) <= 40:
                        context["selected_form_preview"] = [
                            _trim_block_for_preview(block) for block in doc["blocks"]
                        ]
        if source_previews := self._source_previews(template_id, supplementary_document_ids):
            context["source_previews"] = source_previews
        if conversation_id:
            context["recent_outputs"] = self.store.recent_artifacts(self.workspace, conversation_id)
        if related_sessions := self.store.recent_sessions(
            self.workspace, exclude_conversation=conversation_id
        ):
            context["related_sessions"] = related_sessions
        return context

    def _source_previews(
        self, template_id: str | None, supplementary_document_ids: list[str] | None
    ) -> list[dict]:
        non_memory_sources = [
            doc["id"]
            for doc in self.store.documents(self.workspace, include_memory_documents=False)
            if doc["role"] == "source" and doc["id"] != template_id
        ]
        candidate_ids = list(
            dict.fromkeys([*(supplementary_document_ids or ()), *non_memory_sources])
        )
        previews: list[dict] = []
        used_chars = 0
        for doc_id in candidate_ids:
            if len(previews) >= MAX_SOURCE_PREVIEW_DOCS or used_chars >= MAX_SOURCE_PREVIEW_CHARS:
                break
            try:
                doc = self.store.document(self.workspace, doc_id)
            except NotFoundError:
                continue
            if doc["role"] != "source":
                continue
            non_empty = [
                _trim_block_for_preview(block)
                for block in doc["blocks"]
                if block["text"].strip()
            ]
            if not non_empty or len(non_empty) > MAX_SOURCE_PREVIEW_DOC_BLOCKS:
                continue
            doc_chars = sum(len(block["text"]) for block in non_empty)
            if (
                doc_chars > MAX_SOURCE_PREVIEW_DOC_CHARS
                or used_chars + doc_chars > MAX_SOURCE_PREVIEW_CHARS
            ):
                continue
            previews.append(
                {
                    "id": doc["id"],
                    "name": doc["name"],
                    "total": len(doc["blocks"]),
                    "blocks": non_empty,
                }
            )
            used_chars += doc_chars
        return previews
