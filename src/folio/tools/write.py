import json
import re
from collections.abc import Sequence
from itertools import chain
from pathlib import Path
from typing import Literal

from openpyxl.utils import get_column_letter

from folio.documents import TEMPLATE_FORMATS, generate_summary_table
from folio.documents.annotations import export_annotated_copy
from folio.documents.delivery import DELIVERY_FORMATS, inspect_delivery
from folio.documents.docx_write import write_docx
from folio.documents.metadata import scalar_type
from folio.documents.missing import (
    citation_key,
    parse_missing_items,
    reconcile_missing,
    reconcile_notices,
)
from folio.documents.validation import DocumentValidationError
from folio.documents.xlsx_write import write_xlsx
from folio.store import uid
from folio.tools.evidence import evidence_call, verify_citations
from folio.tools.media import (
    apply_document_edit,
    build_extraction_payload,
    create_rich_docx_file,
    display_name,
    effective_row_sources,
    resolve_edit_source,
    resolve_image_embeds,
    verify_patch_with_path,
)
from folio.tools.models import (
    AnnotationInput,
    ImageEmbed,
    MissingItem,
    Patch,
    RowBatch,
    SummaryRow,
)
from folio.tools.reviewer import prepare_review, run_llm_review, verify_patch_collecting
from folio.tools.source_rows import read_source_rows
from folio.tools.values import filter_idempotent_entries


class WriteOperations:
    def cite(self, citations, *, target_id=None, collect_quote_issues=None):
        verify_citations(
            self.store,
            self.workspace,
            self.task,
            citations,
            target_id=target_id,
            collect_quote_issues=collect_quote_issues,
        )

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
        notices: list[str] | None = None,
        *,
        batches: Sequence[RowBatch] = (),
        base_artifact_id: str | None = None,
        missing_items: Sequence[MissingItem] | None = None,
        exemplar_mode: bool = False,
        images: Sequence[ImageEmbed] = (),
    ):
        if not patches and not batches and not images:
            raise DocumentValidationError(
                "empty_write_plan", ["patches"],
                "请提供至少一个填写位置、行批次或截图插图",
            )
        missing, target_payload, conflicts, argument_paths = parse_missing_items(
            None if missing_items is None else [
                item.model_dump(exclude_none=True) if hasattr(item, "model_dump") else item
                for item in missing_items
            ]
        )
        document = self.store.document(self.workspace, template_id, with_blocks=False)
        original = Path(document["path"])
        if document["role"] == "archived" or original.suffix not in TEMPLATE_FORMATS:
            raise DocumentValidationError(
                "invalid_template", ["template_id"],
                "待填表格仅支持工作区中可用的 .docx、.xlsx 文件",
            )
        if any((batch.sheet is not None) != (original.suffix == ".xlsx") for batch in batches):
            raise DocumentValidationError(
                "invalid_batch_target", ["batches"],
                "行批次目标类型与表单格式不一致；Excel 用 sheet，Word 用 table",
            )

        base_artifact_id = base_artifact_id or self.selected_base(template_id)
        source, prior = original, {}
        if base_artifact_id:
            base = self.store.artifact(self.workspace, base_artifact_id)
            prior = json.loads(base["report"])
            source = Path(base["path"])
            if (
                source.suffix != original.suffix
                or prior.get("kind") not in {"template_fill", "document_edit"}
                or (prior.get("template_id") or prior.get("document_id")) != template_id
            ):
                raise DocumentValidationError(
                    "wrong_base_artifact", ["base_artifact_id"],
                    "续填须使用同一待填表格的已有填写产物；优先使用最近一次成功返回的 artifact_id",
                )

        sheet_cache = {}
        row_batches = [
            batch.model_copy(
                update={
                    "rows": read_source_rows(
                        self.store,
                        self.workspace,
                        batch.source,
                        target_id=template_id,
                        sheet_cache=sheet_cache,
                    ),
                }
            )
            if batch.source
            else batch
            for batch in batches
        ]
        review_model, discrepancies, cite_for_fill = prepare_review(self, target_id=template_id)
        cite_for_fill(
            citation
            for entry in chain(patches, *(batch.rows for batch in row_batches))
            for citation in chain(
                entry.sources, *(getattr(entry, "cell_sources", {}) or {}).values()
            )
        )
        for p_idx, patch in enumerate(patches):
            verify_patch_collecting(
                patch, cite_for_fill, ["patches", p_idx], discrepancies, verify_patch_with_path
            )
        verified_batches = []
        for b_idx, batch in enumerate(row_batches):
            updated_rows = []
            for r_idx, row in enumerate(batch.rows):
                narrowed_cells = dict(row.cell_sources)
                for index, (header, value) in enumerate(
                    zip(batch.headers, row.values, strict=True)
                ):
                    if value is None:
                        continue
                    kind = batch.column_types.get(header) or scalar_type(value)
                    sources = effective_row_sources(row, index, value, kind)
                    if index not in row.cell_sources and sources is not row.sources:
                        narrowed_cells[index] = sources
                    verify_patch_collecting(
                        Patch(
                            address=f"batches[{b_idx}].rows[{r_idx}].values[{index}] ({header})",
                            value=value,
                            data_type=kind,
                            sources=sources,
                            derivation=row.derivations.get(index),
                        ),
                        cite_for_fill,
                        ["batches", b_idx, "rows", r_idx, "values", index],
                        discrepancies,
                        verify_patch_with_path,
                    )
                updated_rows.append(
                    row.model_copy(update={"cell_sources": narrowed_cells})
                    if len(narrowed_cells) != len(row.cell_sources)
                    else row
                )
            verified_batches.append(batch.model_copy(update={"rows": updated_rows}))
        row_batches = verified_batches
        notices = run_llm_review(self, review_model, discrepancies or [], notices)
        entries = [patch.model_dump() for patch in patches]
        plans = [batch.model_dump(exclude={"source"}) for batch in row_batches]
        evidence_contexts = {
            citation_key(source.model_dump()): source._verified_text
            for entry in chain(patches, *(batch.rows for batch in row_batches))
            for source in chain(
                entry.sources,
                *(getattr(entry, "cell_sources", {}) or {}).values(),
                *(
                    chain(inp.sources, inp.unit_sources)
                    for inp in (
                        getattr(getattr(entry, "derivation", None), "inputs", None) or ()
                    )
                ),
            )
        }
        artifact, output = self.output_path(original.suffix)
        previous = prior.get("patches", [])
        image_specs, image_records = (
            resolve_image_embeds(self.store, self.workspace, images, target_id=template_id)
            if images
            else (None, [])
        )
        entries = filter_idempotent_entries(
            entries, previous, has_other_work=bool(plans or image_specs)
        )
        all_images = [*prior.get("embedded_images", []), *image_records]
        try:
            writer = write_xlsx if original.suffix == ".xlsx" else write_docx
            writer_kwargs = {"images": image_specs} if image_specs else {}
            written, validation = writer(
                source,
                output,
                entries,
                plans,
                original=original,
                prior_patches=previous,
                exemplar_mode=exemplar_mode,
                **writer_kwargs,
            )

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
                **({"embedded_images": all_images} if all_images else {}),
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
            if exemplar_mode:
                report["exemplar_mode"] = True
            suffix_label = "范例克隆" if exemplar_mode else "已填写"
            display = f"{Path(document['name']).stem} · {suffix_label}{original.suffix}"
            return self.publish(output, artifact, report, display)
        except BaseException:
            output.unlink(missing_ok=True)
            raise

    @evidence_call
    def create_table(
        self,
        title: str,
        columns: list[str] = (),
        rows: list[SummaryRow] = (),
        format: Literal["xlsx", "docx"] = "xlsx",
        sheet_name: str = "汇总表",
        notes: str = "",
        *,
        missing_items: Sequence[MissingItem] | None = None,
        summary_formulas: dict[int, str] | None = None,
        sections: list[dict] | None = None,
        header_text: str = "",
        footer_text: str = "",
        page_numbers: bool = False,
        images: Sequence[ImageEmbed] = (),
    ):
        clean_title = title.strip() or "数据汇总表"
        missing, target_payload, conflicts, argument_paths = parse_missing_items(
            None if missing_items is None else [
                item.model_dump(exclude_none=True) if hasattr(item, "model_dump") else item
                for item in missing_items
            ]
        )
        suffix = f".{format.lower().lstrip('.')}"
        if suffix not in {".xlsx", ".docx"}:
            raise ValueError("format 仅支持 xlsx 或 docx")
        if sections is not None:
            if suffix != ".docx":
                raise ValueError("sections 富文本文档构建仅支持 format='docx'")
            artifact, output = self.output_path(".docx")
            try:
                image_records = create_rich_docx_file(
                    self.store, self.workspace, output, title=clean_title, sections=sections,
                    header_text=header_text, footer_text=footer_text,
                    page_numbers=page_numbers, images=images,
                )
                report = {
                    "kind": "generated_table",
                    "title": clean_title,
                    "columns": [],
                    "patches": [],
                    "sections_count": len(sections),
                    "missing": missing or [],
                    **({"embedded_images": image_records} if image_records else {}),
                }
                report.update(reconcile_missing(
                    output, report, missing=missing, targets=target_payload, conflicts=conflicts,
                    paths=argument_paths, task_id=self.task,
                ))
                return self.publish(output, artifact, report, f"{display_name(clean_title)}.docx")
            except BaseException:
                output.unlink(missing_ok=True)
                raise
        if not columns or not rows:
            raise ValueError("请提供表头列名与至少一行数据")
        if any(len(row.values) != len(columns) for row in rows):
            raise ValueError("每行数据必须与列数一致")
        review_model, discrepancies, cite_for_table = prepare_review(self)
        cite_for_table(
            citation
            for row in rows
            for citation in chain(row.sources, *row.cell_sources.values())
        )
        resolved_cell_sources = {}
        for r_idx, row in enumerate(rows):
            for index, (col_name, value) in enumerate(zip(columns, row.values, strict=True)):
                kind = scalar_type(value)
                sources = effective_row_sources(row, index, value, kind)
                resolved_cell_sources[r_idx, index] = sources
                verify_patch_collecting(
                    Patch(
                        address=f"rows[{r_idx}].values[{index}] ({col_name})",
                        value=value,
                        sources=sources,
                        derivation=row.derivations.get(index),
                    ),
                    cite_for_table,
                    ["rows", r_idx, "values", index],
                    discrepancies,
                    verify_patch_with_path,
                )
        review_notices = run_llm_review(self, review_model, discrepancies or [], None)
        artifact, output = self.output_path(suffix)
        safe_sheet = re.sub(r"[\\/*?:\[\]]", "_", sheet_name.strip())[:31] or "汇总表"
        raw_rows = [r.values for r in rows]

        patches_report = []
        for r_idx, row in enumerate(rows):
            for c_idx, col_name in enumerate(columns):
                sources_dump = [
                    s.model_dump() for s in resolved_cell_sources[r_idx, c_idx]
                ]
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
            **({"notices": review_notices} if review_notices else {}),
        }
        try:
            generate_summary_table(
                output, clean_title, columns, raw_rows, sheet_name=safe_sheet, notes=notes,
                summary_formulas=summary_formulas,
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
        report, db_records, display_name = build_extraction_payload(
            self.store, self.workspace, self.cite, fields, title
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
        styles: list[dict] | None = None,
        delete_pages: list[int] | None = None,
        keep_pages: list[int] | None = None,
        merge_document_ids: Sequence[str] | None = None,
        delete_paragraphs: list[int] | None = None,
        images: Sequence[ImageEmbed] | None = None,
        export_pdf: bool = False,
        **options,
    ):
        doc, source, earlier_edits, base_artifact_id = resolve_edit_source(
            self.store,
            self.workspace,
            self.task,
            document_id,
            base_artifact_id,
            self.selected_base,
        )
        pairs = [
            (item["old"], item.get("new", "")) for item in replacements or [] if item.get("old")
        ]
        if old:
            pairs.insert(0, (old, new))
        out_suffix = ".pdf" if export_pdf else source.suffix
        artifact, output = self.output_path(out_suffix)
        try:
            operations, count, image_records = apply_document_edit(
                self.store,
                self.workspace,
                document_id,
                doc["name"],
                source,
                output,
                pairs=pairs,
                paragraph=paragraph,
                bold=bold,
                alignment=alignment,
                append_paragraphs=append_paragraphs,
                styles=styles,
                delete_pages=delete_pages,
                keep_pages=keep_pages,
                merge_document_ids=merge_document_ids,
                delete_paragraphs=delete_paragraphs,
                images=images,
                export_pdf=export_pdf,
                options=options,
            )
            all_images = [*earlier_edits.get("embedded_images", []), *image_records]
            display = f"{Path(doc['name']).stem} · 已修改{out_suffix}"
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
                    **({"embedded_images": all_images} if all_images else {}),
                },
                display,
            )
        except BaseException:
            output.unlink(missing_ok=True)
            raise

    def remember(self, label: str, value: str, category: str = ""):
        task = self.store.task(self.workspace, self.task)
        label, value, category = label.strip(), value.strip(), category.strip()
        if not label or not value or len(label) > 80 or len(value) > 4000 or len(category) > 40:
            raise ValueError("标题、分组或内容长度超出限制")
        if task.get("allow_memory"):
            return self.store.remember(self.workspace, label, value, category=category)
        if not self.suggest_memories:
            raise ValueError("未授权保存本轮告知的信息")
        return self.store.suggest_memory(
            self.workspace, self.task, label, value, category=category
        )

    def annotate(
        self,
        target_id: str,
        annotations: Sequence[AnnotationInput],
        *,
        kind: Literal["document", "artifact"] = "document",
        export_copy: bool = True,
    ):
        if not annotations:
            raise ValueError("请提供至少一条批注")
        if kind == "artifact":
            target = self.store.artifact(self.workspace, target_id)
            source = Path(target["path"])
            name = target["name"]
        else:
            target = self.store.document(self.workspace, target_id, with_blocks=False)
            if target["role"] == "archived":
                raise ValueError("无法批注已归档的文档")
            source = Path(target["path"])
            name = target["name"]

        saved = []
        payloads = []
        for item in annotations:
            entry = item.model_dump() if hasattr(item, "model_dump") else dict(item)
            record = self.store.add_annotation(
                self.workspace,
                kind,
                target_id,
                entry["address"],
                entry["content"],
                quote=entry.get("quote", ""),
                author="Folio",
                color=entry.get("color", "amber"),
            )
            saved.append(record)
            payloads.append({**record, "free_text": bool(entry.get("free_text"))})

        result = {"annotation_count": len(saved), "annotations": saved}
        if export_copy:
            artifact, output = self.output_path(source.suffix)
            try:
                operations = export_annotated_copy(source, output, payloads)
                display = f"{Path(name).stem} · 已批注{source.suffix}"
                published = self.publish(
                    output,
                    artifact,
                    {
                        "kind": "annotated_copy",
                        "target_kind": kind,
                        "target_id": target_id,
                        **({"document_id": target_id} if kind == "document" else {}),
                        "operations": operations,
                        "annotation_count": len(saved),
                    },
                    display,
                )
                result.update(published)
            except BaseException:
                output.unlink(missing_ok=True)
                raise
        return result
