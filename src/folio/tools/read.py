import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Literal

from folio.documents import TEMPLATE_FORMATS, form_structure
from folio.documents.artifact_read import artifact_blocks
from folio.documents.xlsx_read import xlsx_source_structure
from folio.errors import NotFoundError
from folio.tools.search import search_sources


@lru_cache(maxsize=64)
def _cached_form_structure(path_str: str, mtime_ns: int, size: int) -> dict:
    return form_structure(Path(path_str))


def _form_structure_cached(path: Path) -> dict:
    stat = path.stat()
    return copy.deepcopy(_cached_form_structure(str(path), stat.st_mtime_ns, stat.st_size))


def clamp_read_limit(limit: int) -> int:
    return max(1, min(100, limit))


def _trim_block_for_read(block: dict) -> dict:
    """Keep compact Excel row payloads concise while preserving formatted/formula cell metadata."""
    cells = block.get("cells")
    if not cells:
        return block
    notable = [
        cell
        for cell in cells
        if cell.get("format_notice")
        or cell.get("formula_notice")
        or cell.get("cell_type") in {"f", "array_result"}
        or (
            cell.get("raw_value") is not None
            and str(cell["raw_value"]) != cell.get("display_text", "")
        )
    ]
    if notable:
        return {"address": block["address"], "text": block["text"], "cells": notable}
    return {"address": block["address"], "text": block["text"]}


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
    ):
        if offset < 0:
            raise ValueError("offset 须大于或等于 0")
        limit = clamp_read_limit(limit)
        if kind == "artifact":
            artifact = self.store.artifact(self.workspace, document_id)
            path = Path(artifact["path"])
            report = json.loads(artifact["report"])
            blocks = artifact_blocks(path, report)
            result = {
                "name": artifact["name"],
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
            return {"id": document_id, "offset": offset, **result}
        doc = self.store.document(self.workspace, document_id)
        path = Path(doc["path"])
        page = [_trim_block_for_read(block) for block in doc["blocks"][offset : offset + limit]]
        result = {
            "id": doc["id"],
            "name": doc["name"],
            "role": doc["role"],
            "doc_type": doc.get("doc_type", ""),
            "summary": doc.get("summary", ""),
            "total": len(doc["blocks"]),
            "offset": offset,
            "blocks": page,
        }
        if include_structure:
            if doc["role"] == "source" and path.suffix.lower() == ".xlsx":
                result["structure"] = {"sheets": xlsx_source_structure(doc["blocks"])}
            else:
                result["structure"] = _form_structure_cached(path)
        return result

    def search(self, queries: list[str], limit: int = 20):
        return search_sources(self.store, self.workspace, queries, limit)

    def task_context(self, template_id: str | None, conversation_id: str | None):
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
                            _trim_block_for_read(block) for block in doc["blocks"]
                        ]
        if conversation_id:
            context["recent_outputs"] = self.store.recent_artifacts(self.workspace, conversation_id)
        return context
