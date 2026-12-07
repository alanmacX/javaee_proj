import json
from pathlib import Path
from typing import Literal

from folio.documents import form_structure
from folio.documents.artifact_read import artifact_blocks
from folio.documents.text import text_form_structure
from folio.errors import NotFoundError
from folio.tools.search import search_sources


def clamp_read_limit(limit: int) -> int:
    return max(1, min(100, limit))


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
    structure = form_structure(
        path,
        append_starts=(report.get("validation") or {}).get("append_start"),
        original=original,
        written_addresses=written,
        allow_append=allow_append,
        slot_patches=report.get("patches", ()),
    )
    if path.suffix in {".txt", ".md"} and report.get("kind") == "template_fill":
        template = store.document(workspace, report["template_id"], with_blocks=False)
        # Slot indexes belong to the original line, even after preceding slots disappear.
        structure["text_slots"] = [
            slot for slot in text_form_structure(Path(template["path"]), limit=1000)
            if slot["address"] not in written
        ][:40]
    return structure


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
        result = {
            "id": doc["id"],
            "name": doc["name"],
            "role": doc["role"],
            "doc_type": doc.get("doc_type", ""),
            "summary": doc.get("summary", ""),
            "total": len(doc["blocks"]),
            "offset": offset,
            "blocks": doc["blocks"][offset : offset + limit],
        }
        if include_structure:
            result["structure"] = form_structure(Path(doc["path"]))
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
        if conversation_id:
            context["recent_outputs"] = self.store.recent_artifacts(self.workspace, conversation_id)
        return context
