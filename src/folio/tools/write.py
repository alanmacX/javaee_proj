import json
import re
from collections.abc import Sequence
from itertools import chain
from pathlib import Path
from typing import Literal

from openpyxl.utils import get_column_letter

from folio.documents import TEMPLATE_FORMATS, generate_summary_table
from folio.documents.delivery import DELIVERY_FORMATS, inspect_delivery
from folio.documents.docx_edit import edit_docx
from folio.documents.docx_write import write_docx
from folio.documents.metadata import scalar_type
from folio.documents.missing import reconcile_missing
from folio.documents.missing_arguments import missing_arguments, reconcile_notices
from folio.documents.missing_resolution import citation_key
from folio.documents.text import edit_text, write_text_form
from folio.documents.xlsx_write import write_xlsx
from folio.store import uid
from folio.tools.evidence import evidence_call, verify_citations
from folio.tools.models import MissingItem, MissingTarget, Patch, RowBatch, SummaryRow
from folio.tools.source_rows import read_source_rows
from folio.tools.values import verify_patch

_FILLABLE_FORMATS = TEMPLATE_FORMATS | {".md", ".txt"}


def _display_name(title: str):
    return re.sub(r'[\\/:*?"<>|]', "_", title.strip())[:60]


def _target_payload(targets):
    return None if targets is None else {
        key: [item.model_dump() if isinstance(item, MissingTarget) else item for item in items]
        for key, items in targets.items()
    }


class WriteOperations:
    def cite(self, citations, *, target_id=None):
        verify_citations(self.store, self.workspace, self.task, citations, target_id=target_id)

    def publish(self, path, artifact, report, name, *, records=()):
        if path.suffix.lower() in DELIVERY_FORMATS:
            original = None
            if document_id := report.get("template_id") or report.get("document_id"):
                original = Path(self.store.document(self.workspace, document_id, with_blocks=False)[
                    "path"
                ])
            report.update(inspect_delivery(path, report, original=original))
        self.store.save_artifact(self.workspace, self.task, artifact, path, report, name, records)
        return {"artifact_id": artifact, "name": name, "report": report}

    def output_path(self, suffix: str):
        directory = self.store.root / self.workspace / "outputs"
        directory.mkdir(parents=True, exist_ok=True)
        artifact = uid()
        return artifact, directory / f"{artifact}{suffix}"

    def selected_base(self, document_id):
        task = self.store.task(self.workspace, self.task)
        if base_id := task.get("base_artifact_id"):
            artifact = self.store.artifact(self.workspace, base_id)
            report = json.loads(artifact["report"])
            if (report.get("template_id") or report.get("document_id")) == document_id:
                return base_id
        return None

    @evidence_call
    def fill(
        self,
        template_id: str,
        patches: Sequence[Patch] = (),
        missing: list[str] | None = None,
        notices: list[str] | None = None,
        *,
        batches: Sequence[RowBatch] = (),
        base_artifact_id: str | None = None,
        missing_targets: dict[str, list[MissingTarget]] | None = None,
        missing_items: Sequence[MissingItem] | None = None,
    ):
        if not patches and not batches:
            raise ValueError("请提供至少一个填写位置或行批次")
        missing, target_payload, conflicts, argument_paths = missing_arguments(
            missing, _target_payload(missing_targets),
            None if missing_items is None else [
                item.model_dump(exclude_none=True) if hasattr(item, "model_dump") else item
                for item in missing_items
            ],
        )
        document = self.store.document(self.workspace, template_id, with_blocks=False)
        original = Path(document["path"])
        if document["role"] == "archived" or original.suffix not in _FILLABLE_FORMATS:
            raise ValueError("表单须为工作区中可填写的文件")
        if batches and original.suffix not in TEMPLATE_FORMATS:
            raise ValueError("行批次仅支持 Excel 或 Word 表格")
        if any((batch.sheet is not None) != (original.suffix == ".xlsx") for batch in batches):
            raise ValueError("行批次目标类型与表单格式不一致")

        base_artifact_id = base_artifact_id or self.selected_base(template_id)
        source, prior = original, {}
        if base_artifact_id:
            base = self.store.artifact(self.workspace, base_artifact_id)
            prior = json.loads(base["report"])
            source = Path(base["path"])
            if (
                source.suffix != original.suffix
                or prior.get("kind") != "template_fill"
                or prior.get("template_id") != template_id
            ):
                raise ValueError("续填须使用同一待填表格的已有填写产物")

        row_batches = [
            batch.model_copy(
                update={
                    "rows": read_source_rows(
                        self.store,
                        self.workspace,
                        batch.source,
                        target_id=template_id,
                    ),
                }
            )
            if batch.source
            else batch
            for batch in batches
        ]
        self.cite(
            (
                citation
                for entry in chain(patches, *(batch.rows for batch in row_batches))
                for citation in entry.sources
            ),
            target_id=template_id,
        )
        for patch in patches:
            verify_patch(patch, lambda citations: self.cite(citations, target_id=template_id))
        for batch in row_batches:
            for row in batch.rows:
                for index, (header, value) in enumerate(
                    zip(batch.headers, row.values, strict=True)
                ):
                    if value is None:
                        continue
                    kind = batch.column_types.get(header) or scalar_type(value)
                    sources = row.cell_sources.get(index, row.sources)
                    self.cite(sources, target_id=template_id)
                    verify_patch(
                        Patch(
                            address=f"column:{index}", value=value, data_type=kind,
                            sources=sources, derivation=row.derivations.get(index),
                        ),
                        lambda citations: self.cite(citations, target_id=template_id),
                    )
        entries = [patch.model_dump() for patch in patches]
        plans = [batch.model_dump(exclude={"source"}) for batch in row_batches]
        evidence_contexts = {
            citation_key(source.model_dump()): source._verified_text
            for entry in chain(patches, *(batch.rows for batch in row_batches))
            for source in chain(
                entry.sources, *(getattr(entry, "cell_sources", {}) or {}).values()
            )
        }
        artifact, output = self.output_path(original.suffix)
        previous = prior.get("patches", [])
        try:
            if original.suffix in TEMPLATE_FORMATS:
                writer = write_xlsx if original.suffix == ".xlsx" else write_docx
                written, validation = writer(
                    source, output, entries, plans, original=original, prior_patches=previous,
                )
            else:
                write_text_form(source, output, entries, original=original, prior_patches=previous)
                written, validation = entries, None

            for patch in written:
                if not patch.get("data_type"):
                    patch["data_type"] = scalar_type(patch["value"])
            report = {
                "kind": "template_fill",
                "template_id": template_id,
                "patches": [*previous, *written],
                "missing": list(
                    dict.fromkeys(
                        missing if missing is not None else prior.get("missing", []) or []
                    )
                ),
            }
            report.update(reconcile_notices(prior, notices, task_id=self.task))
            report["written_count"] = len(written)
            report["written_this_run"] = [
                {key: patch[key] for key in ("address", "slot_index", "placeholder", "sources")
                 if key in patch}
                for patch in written
            ]
            if validation:
                count = len({p["address"] for p in report["patches"]})
                report["validation"] = {**validation, "total_written_cells": count}
            report.update(reconcile_missing(
                output, report, original=original, prior=prior, missing=missing,
                targets=target_payload, conflicts=conflicts, paths=argument_paths,
                task_id=self.task, written=written,
                selected_documents=self.store.task(self.workspace, self.task).get(
                    "supplementary_document_ids", []
                ),
                values_verified=True,
                evidence_contexts=evidence_contexts,
            ))
            if base_artifact_id:
                report["base_artifact_id"] = base_artifact_id
            display = f"{Path(document['name']).stem} · 已填写{original.suffix}"
            return self.publish(output, artifact, report, display)
        except BaseException:
            output.unlink(missing_ok=True)
            raise

    @evidence_call
    def create_table(
        self,
        title: str,
        columns: list[str],
        rows: list[SummaryRow],
        format: Literal["xlsx", "docx"] = "xlsx",
        sheet_name: str = "汇总表",
        notes: str = "",
        missing: list[str] | None = None,
        *,
        missing_targets: dict[str, list[MissingTarget]] | None = None,
        missing_items: Sequence[MissingItem] | None = None,
    ):
        clean_title = title.strip() or "数据汇总表"
        missing, target_payload, conflicts, argument_paths = missing_arguments(
            missing, _target_payload(missing_targets),
            None if missing_items is None else [
                item.model_dump(exclude_none=True) if hasattr(item, "model_dump") else item
                for item in missing_items
            ],
        )
        if not columns or not rows:
            raise ValueError("请提供表头列名与至少一行数据")
        if any(len(row.values) != len(columns) for row in rows):
            raise ValueError("每行数据必须与列数一致")
        self.cite(citation for row in rows for citation in row.sources)
        for row in rows:
            for index, value in enumerate(row.values):
                sources = row.cell_sources.get(index, row.sources)
                self.cite(sources)
                verify_patch(
                    Patch(
                        address=f"column:{index}", value=value, sources=sources,
                        derivation=row.derivations.get(index),
                    ),
                    self.cite,
                )
        suffix = f".{format.lower().lstrip('.')}"
        if suffix not in {".xlsx", ".docx"}:
            raise ValueError("format 仅支持 xlsx 或 docx")
        artifact, output = self.output_path(suffix)
        safe_sheet = re.sub(r"[\\/*?:\[\]]", "_", sheet_name.strip())[:31] or "汇总表"
        raw_rows = [r.values for r in rows]

        patches_report = []
        for r_idx, row in enumerate(rows):
            for c_idx, col_name in enumerate(columns):
                sources_dump = [s.model_dump() for s in row.cell_sources.get(c_idx, row.sources)]
                val = row.values[c_idx] if c_idx < len(row.values) else ""
                if str(val).strip() == "":
                    continue
                if suffix == ".xlsx":
                    addr = f"{safe_sheet}!{get_column_letter(c_idx + 1)}{r_idx + 3}"
                else:
                    addr = f"table:0/row:{r_idx + 1}/cell:{c_idx}"
                patches_report.append(
                    {
                        "address": addr,
                        "value": val,
                        "sources": sources_dump,
                        "explanation": f"列「{col_name}」",
                        "data_type": scalar_type(val),
                        **({"derivation": row.derivations[c_idx].model_dump()}
                           if c_idx in row.derivations else {}),
                    }
                )

        report = {
            "kind": "generated_table",
            "title": clean_title,
            "columns": columns,
            "patches": patches_report,
            "missing": missing or [],
        }
        try:
            generate_summary_table(
                output, clean_title, columns, raw_rows, sheet_name=safe_sheet, notes=notes
            )
            report.update(reconcile_missing(
                output, report, missing=missing, targets=target_payload, conflicts=conflicts,
                paths=argument_paths, task_id=self.task,
            ))
            display_stem = re.sub(r"[\\/:*?\"<>|]", "_", clean_title)[:60]
            return self.publish(output, artifact, report, f"{display_stem}{suffix}")
        except BaseException:
            output.unlink(missing_ok=True)
            raise

    @evidence_call
    def extract(self, fields: list[Patch], title: str = ""):
        if not fields:
            raise ValueError("请至少指定一个提取字段")
        self.cite(citation for field in fields for citation in field.sources)
        artifact, output = self.output_path(".json")
        enriched_fields = []
        db_records = []
        doc_names = {d["id"]: d["name"] for d in self.store.documents(self.workspace)}
        for field in fields:
            dtype = field.data_type or scalar_type(field.value)
            verify_patch(field, self.cite)
            dumped = field.model_dump()
            dumped["data_type"] = dtype
            enriched_fields.append(dumped)
            primary = field.sources[0]
            db_records.append(
                {
                    "record_group": field.record_group,
                    "field_name": field.address,
                    "field_value": field.value,
                    "data_type": dtype,
                    "document_id": primary.document_id,
                    "document_name": (
                        "来源指令" if primary.document_id == "task_input"
                        else doc_names.get(primary.document_id, "参考资料")
                    ),
                    "source_task_id": primary.source_task_id,
                    "address": primary.address,
                    "quote": primary.quote,
                }
            )
        report = {
            "kind": "extraction",
            "title": title.strip() or "提取结果",
            "fields": enriched_fields,
        }
        display_name = (
            f"{_display_name(title)} · 提取结果.json" if title.strip() else "提取结果.json"
        )
        try:
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            published = self.publish(output, artifact, report, display_name, records=db_records)
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        published["saved_records"] = len(db_records)
        return published

    def edit(
        self,
        document_id: str,
        old: str = "",
        new: str = "",
        paragraph: int | None = None,
        bold: bool | None = None,
        alignment: str | None = None,
        *,
        replacements: list[dict] | None = None,
        append_paragraphs: list[str] | None = None,
        base_artifact_id: str | None = None,
        **options,
    ):
        doc = self.store.document(self.workspace, document_id, with_blocks=False)
        source = Path(doc["path"])
        if doc["role"] == "archived" or source.suffix not in {".docx", ".txt", ".md"}:
            raise ValueError("仅支持修改可用的 .docx、.txt、.md 文档")
        earlier_edits = {}
        base_artifact_id = base_artifact_id or self.selected_base(document_id)
        if base_artifact_id:
            base = self.store.artifact(self.workspace, base_artifact_id)
            prior = json.loads(base["report"])
            base_path = Path(base["path"])
            if (
                (prior.get("document_id") or prior.get("template_id")) != document_id
                or prior.get("kind") not in {"document_edit", "template_fill"}
                or base_path.suffix != source.suffix
            ):
                raise ValueError("继续编辑须使用同一资料的已有生成文件")
            source = base_path
            if base["task"] == self.task and prior["kind"] == "document_edit":
                earlier_edits = prior
        pairs = [
            (item["old"], item.get("new", "")) for item in replacements or [] if item.get("old")
        ]
        if old:
            pairs.insert(0, (old, new))
        artifact, output = self.output_path(source.suffix)
        try:
            if source.suffix == ".docx":
                operations, count = edit_docx(
                    source,
                    output,
                    pairs,
                    paragraph=paragraph,
                    bold=bold,
                    alignment=alignment,
                    append_paragraphs=append_paragraphs,
                    **options,
                )
            else:
                if any(
                    v is not None and v != ""
                    for v in (paragraph, bold, alignment, *options.values())
                ):
                    raise ValueError("纯文本文件支持文字替换和文末追加")
                operations, count = edit_text(source, output, pairs, append_paragraphs)
            display = f"{Path(doc['name']).stem} · 已修改{source.suffix}"
            return self.publish(
                output,
                artifact,
                {
                    "kind": "document_edit",
                    "document_id": document_id,
                    **({"base_artifact_id": base_artifact_id} if base_artifact_id else {}),
                    "old": old,
                    "new": new,
                    "replacements": earlier_edits.get("replacements", 0) + count,
                    "paragraph": paragraph,
                    "bold": bold,
                    "alignment": alignment,
                    "operations": [*earlier_edits.get("operations", []), *operations],
                },
                display,
            )
        except BaseException:
            output.unlink(missing_ok=True)
            raise

    def remember(self, label: str, value: str):
        task = self.store.task(self.workspace, self.task)
        request = task["request"]
        # The composer appends quoted document text after this marker.
        instruction = request.partition("[批注引用 · ")[0].strip()
        instruction = re.sub(
            r'「[^」]*」|“[^”]*”|‘[^’]*’|"[^"]*"|`[^`]*`|(?m:^>[^\n]*)',
            "…",
            instruction,
        )
        command = (
            r"(?:请\s*)?(?:帮我\s*)?(?:记住|记下来|记一下|保存常用信息|(?:please\s+)?remember\b)"
        )
        # An affirmative command can also follow the fact as a separate, final clause.
        trailing = (
            rf"[,，。.!！;；\n]\s*{command}\s*"
            r"[^,，。.!！;；?？\n]*[。.!！\s]*$"
        )
        if not task.get("allow_memory") and not (
            re.match(command, instruction, re.I) or re.search(trailing, instruction, re.I)
        ):
            raise ValueError("请在发送指令时勾选「允许保存常用信息」，确认后可保存本轮告知的信息")
        label, value = label.strip(), value.strip()
        if not label or not value or len(label) > 80 or len(value) > 4000:
            raise ValueError("标题或内容长度超出限制")
        return self.store.remember(self.workspace, label, value)
