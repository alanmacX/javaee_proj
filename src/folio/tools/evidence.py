import re
from collections.abc import Iterable
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import cached_property, wraps
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple

from folio.documents.xlsx_read import (
    EXCEL_COLUMNS,
    EXCEL_COMPACT_ROW_RE,
    EXCEL_ROWS,
    read_xlsx_rows,
)
from folio.store import Store
from folio.tools.models import Citation

_CELL = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9]\d{0,6})")
_CALL_CONTEXT = ContextVar("folio_evidence_call", default=None)


@contextmanager
def _verification_context(store, workspace, task):
    current = _CALL_CONTEXT.get()
    if current is not None and current[:3] == (store, workspace, task):
        yield current[3:]
        return
    with ExitStack() as files:
        documents = {}
        token = _CALL_CONTEXT.set((store, workspace, task, documents, files))
        try:
            yield documents, files
        finally:
            _CALL_CONTEXT.reset(token)


def evidence_call(operation):
    @wraps(operation)
    def execute(ops, *args, **kwargs):
        with _verification_context(ops.store, ops.workspace, ops.task):
            return operation(ops, *args, **kwargs)

    return execute


@dataclass
class _Evidence:
    name: str
    blocks: dict[str, dict]
    files: ExitStack
    xlsx: Path | None = None
    sheet_rows: dict = field(default_factory=dict)

    @cached_property
    def workbook(self):
        book = load_workbook(self.xlsx, read_only=True)
        self.files.callback(book.close)
        return book

    @cached_property
    def compact_rows(self):
        indexed = {}
        for address in self.blocks:
            sheet, _, coordinate = address.rpartition("!")
            if match := EXCEL_COMPACT_ROW_RE.fullmatch(coordinate):
                indexed[sheet, int(match[1])] = address
        return indexed

    def resolve(self, address: str, value_mode="display"):
        if address in self.blocks:
            block = self.blocks[address]
            cells = block.get("cells") or ([block] if "raw_value" in block else [])
            text = block["text"]
            if value_mode == "raw" and cells:
                if "cells" in block:
                    text = " | ".join(
                        f"{re.sub(r'[0-9]+$', '', cell['address'].rpartition('!')[2])}: "
                        f"{cell['raw_value']}" for cell in cells
                    )
                else:
                    text = "" if block["raw_value"] is None else str(block["raw_value"])
            return address, text, cells
        if self.xlsx is None:
            return None
        sheet, separator, coordinate = address.rpartition("!")
        if separator and len(sheet) >= 2 and sheet[0] == "'" and sheet[-1] == "'":
            unquoted = sheet[1:-1].replace("''", "'")
            if unquoted in self.workbook.sheetnames:
                sheet = unquoted
        match = _CELL.fullmatch(coordinate)
        if not match:
            return None
        if not separator:
            worksheets = self.workbook.worksheets
            if len(worksheets) != 1:
                return None
            sheet = worksheets[0].title

        column_label = match[1].upper()
        row, column = coordinate_to_tuple(f"{column_label}{match[2]}")
        if row > EXCEL_ROWS or column > EXCEL_COLUMNS:
            return None
        address = f"{sheet}!{column_label}{row}"
        if address in self.blocks:
            return self.resolve(address, value_mode)

        compact = self.compact_rows.get((sheet, row))
        if compact is None:
            return None
        value = next((cell for cell in self.blocks[compact].get("cells", [])
                      if cell.get("address") == address), None)
        if value is not None:
            text = str(value["raw_value"]) if value_mode == "raw" else value["display_text"]
            return compact, text, [value]
        if sheet not in self.sheet_rows:
            self.sheet_rows[sheet], _ = read_xlsx_rows(self.workbook[sheet], with_metadata=True)
        value = self.sheet_rows[sheet].get(row, {}).get(column)
        if value is None:
            return None
        # Verify against the selected cell, but save the indexed address for the preview.
        text = str(value["raw_value"]) if value_mode == "raw" else value["display_text"]
        return compact, text, [{"address": address, **value}]

    def address_hint(self):
        if self.xlsx:
            return "请注明工作表名，如「工作表名!A1」，或复制工具返回的完整 address"
        if example := next(iter(self.blocks), None):
            return f"请使用工具返回的 address，例如「{example}」"
        return "请使用 read_document 或 search_sources 返回的 address"


def _load_evidence(store, workspace, task_id, document_id, files):
    if document_id == "task_input":
        task = store.task(workspace, task_id)
        return _Evidence("本次指令", {"request": {"text": task["request"]}}, files)
    doc = store.document(workspace, document_id)
    if doc["role"] != "source":
        raise ValueError("仅可引用个人资料中的内容")
    path = Path(doc["path"])
    return _Evidence(
        doc["name"],
        {block["address"]: block for block in doc["blocks"]},
        files,
        xlsx=path if path.suffix == ".xlsx" else None,
    )


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def verify_citations(
    store: Store,
    workspace: str,
    task_id: str,
    citations: Iterable[Citation],
    *,
    target_id=None,
    collect_quote_issues: list[dict] | None = None,
):
    normalized = []
    with _verification_context(store, workspace, task_id) as (documents, files):
        for citation in citations:
            document_id = citation.document_id
            if document_id == target_id:
                raise ValueError("填写依据须来自目标表单之外的资料")
            source_task = task_id
            if document_id == "task_input" and citation.source_task_id:
                source_task = citation.source_task_id
                source = store.task(workspace, source_task)
                current = store.task(workspace, task_id)
                same_conversation = (
                    current["conversation_id"]
                    and source["conversation_id"] == current["conversation_id"]
                )
                derived_origin = False
                if current["conversation_id"] and not same_conversation:
                    session = store.conversation(workspace, current["conversation_id"])
                    derived_origin = session.get("origin_task_id") == source_task
                if source_task != task_id and (
                    not (same_conversation or derived_origin)
                    or source["status"] != "completed"
                ):
                    raise ValueError("指令引用须来自本次任务或同一对话中已完成的任务")
            key = (document_id, source_task)
            if key not in documents:
                documents[key] = _load_evidence(
                    store, workspace, source_task, document_id, files
                )
            document = documents[key]
            resolved = document.resolve(citation.address, citation.value_mode)
            if resolved is None:
                raise ValueError(
                    f"引用地址不存在：{document.name} · {citation.address}。"
                    f"{document.address_hint()}。"
                )
            address, text, cells = resolved
            if citation.quote not in text and _normalize_ws(citation.quote) not in _normalize_ws(
                text
            ):
                if any(cell.get("cell_type") in {"f", "array_result"} and citation.quote in {
                    str(cell.get("cached_raw_value")), cell.get("cached_display_text")
                } for cell in cells):
                    raise ValueError("该值仅来自未经重算核验的公式缓存，请引用基础数据或重算结果值")
                if collect_quote_issues is None:
                    raise ValueError(
                        f"引用原文不匹配：{document.name} · {citation.address}，"
                        "原文片段不在该地址中。"
                        f"该位置的内容开头：{text[:120]!r}"
                    )
                collect_quote_issues.append(
                    {
                        "path": ["sources"],
                        "address": f"{document.name} · {citation.address}",
                        "value": citation.quote,
                        "rule_issue": "引用原文未完全逐字匹配",
                        "sources": [
                            {
                                "document": document.name,
                                "document_id": document_id,
                                "address": address,
                                "quote": citation.quote,
                                "actual_text": text[:600],
                            }
                        ],
                    }
                )
            citation._verified_text = text
            citation._xlsx_cells = cells
            if address != citation.address:
                normalized.append((citation, address))
            if document_id == "task_input":
                citation.source_task_id = source_task
            elif citation.source_task_id is not None:
                raise ValueError("只有指令引用可以指定来源任务")
    for citation, address in normalized:
        citation.address = address
