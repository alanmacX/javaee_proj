from functools import partial
from typing import Literal

from langchain_core.tools import tool

from folio.tools.events import record_tool, validation_error
from folio.tools.models import (
    AnnotationInput,
    CheckboxToggle,
    ImageAdjust,
    ImageEmbed,
    MissingItem,
    NumberFormatRule,
    PageSetupRule,
    Patch,
    ReplacementPair,
    RowBatch,
    SheetCopy,
    SheetRowDelete,
    StyleRule,
    SummaryRow,
    TableLayoutRule,
    TableRowClone,
    TableRowDelete,
    TrackChange,
)
from folio.tools.summaries import fill_summary, read_request_summary, read_result_summary
from folio.tools.trace import resolution_receipt


def _receipt(result):
    if "report" not in result:
        return result
    report = result["report"]
    return {
        **{key: value for key, value in result.items() if key != "report"},
        **resolution_receipt(report),
        **({"validation": report["validation"]} if "validation" in report else {}),
    }


def register_tools(ops, actor: str):
    execute = partial(record_tool, ops, actor)

    @tool
    def list_documents() -> list[dict]:
        """List workspace documents and templates with IDs, roles, and summaries."""
        return execute("list_documents", ops.store.documents, ops.workspace)

    @tool
    def read_document(
        document_id: str,
        offset: int = 0,
        limit: int = 60,
        kind: Literal["document", "artifact"] = "document",
        include_structure: bool = False,
        compare_to_id: str | None = None,
        compare_to_kind: Literal["document", "artifact"] = "document",
        vision: bool = False,
        vision_page: int = 1,
        vision_prompt: str = "",
    ) -> dict:
        """Read blocks at a zero-based offset, including offsets returned by search_sources.

        Limit is clamped to 1–100. With include_structure, Word/Excel report header_row and
        next_row, PDF reports page_count/has_text/form_fields, and images report dimensions.
        Pass compare_to_id (and compare_to_kind) to get a structured diff against another
        document/artifact. Pass vision=true (and vision_page) for scanned PDFs or images.

        For an existing output, set kind="artifact" and use its ID as document_id.
        Artifact reports include provenance and missing fields. Report items use the same offset.
        """
        return execute(
            "read_document",
            ops.read,
            document_id,
            offset,
            limit,
            kind=kind,
            include_structure=include_structure,
            compare_to_id=compare_to_id,
            compare_to_kind=compare_to_kind,
            vision=vision,
            vision_page=vision_page,
            vision_prompt=vision_prompt,
            summary=read_request_summary(
                ops.store, ops.workspace, document_id, kind, offset, limit
            ),
            completed_summary=read_result_summary,
        )

    @tool
    def search_sources(queries: list[str], limit: int = 20) -> list[dict]:
        """Search workspace sources for verbatim evidence. Limit is clamped to 1–50.

        Each hit has a zero-based block offset for read_document. Excel hits include
        the sheet name and one-based row, including hits on compact row blocks.
        """
        return execute(
            "search_sources",
            ops.search,
            queries,
            limit,
            summary=f"{len(queries)} 个检索词",
        )

    @tool
    def fill_template(
        template_id: str,
        patches: list[Patch] | None = None,
        batches: list[RowBatch] | None = None,
        base_artifact_id: str | None = None,
        notices: list[str] | None = None,
        missing_items: list[MissingItem] | None = None,
        exemplar_mode: bool = False,
        images: list[ImageEmbed] | None = None,
    ) -> dict:
        """Fill blank/placeholder locations or clone-by-example in a .docx or .xlsx form.

        Supply addressed patches and/or ordered row batches. Use verbatim citations.
        For user text, use document_id=task_input and address=request.
        Natural forms without {{}} are supported: blank cells, colon-ending labels (e.g. "姓名："),
        and patches[].replace_text to swap a specific substring (e.g. "☐ 学科竞赛" or "如：张三").
        Set exemplar_mode=True when adapting an already-filled reference/exemplar document
        (without placeholders) into a new version while preserving original typography, borders,
        table headers and formulas.
        For Word (.docx) or Excel (.xlsx) forms that require proof screenshots/images, pass
        images=[{source_document_id, source_kind?, page?, address?, width_cm?, caption?,
        replace_placeholder?, page_break_before?}] to embed an image file or rendered page.
        For repeated placeholders in Word, read word_slots and pass slot_index: the zero-based
        position among ALL slots at that original address, unchanged across continuations.
        Excel citations default to display text; calculations of formatted cells require
        value_mode="raw" and raw_value. Preserve zero-padded IDs and percentage signs when copying.
        Batches name an Excel sheet (one-based rows) or Word table index (zero-based rows)
        and exact target header labels. Use explicit rows with citations or a source region
        with an Excel sheet, inclusive row bounds, and column letters in target order.
        For a derived numeric cell, set rows[].derivations[column_index] with its arithmetic
        operation, cited inputs and units. Column indexes are zero-based in headers/values order.
        Input units must match the source; cite separate unit headers with unit_sources.
        Null skips a value. Continue the same Excel or Word form with base_artifact_id
        from the latest successful fill. Read the current structure and use its header_row
        and next_row for the shown header. Excel fills may also report validation.append_start.
        Bind each numeric column to an unambiguous quote via rows[].cell_sources[column_index].
        Declare remaining issues with
        missing_items=[{description,targets:[{address,placeholder?,slot_index?}]}].
        Blank-cell example: {"description":"Contact needed","targets":[{"address":"Sheet!B2"}]}.
        Multi-slot example: {"description":"Confirm contact","targets":[{"address":"paragraph:0",
        "placeholder":"________","slot_index":1}],"unresolved_conflict":true}.
        placeholder is an EXACT marker already present in the original template, not a field name.
        Omitting missing_items inherits current issues; [] requests removal subject to final-file
        checks. A newly verified write to a bound target can resolve an inherited issue; unresolved
        conflicts remain. notices omitted inherits; [] archives old notices.
        """
        return _receipt(
            execute(
                "fill_template",
                ops.fill,
                template_id,
                patches or [],
                notices,
                batches=batches or [],
                base_artifact_id=base_artifact_id,
                missing_items=missing_items,
                exemplar_mode=exemplar_mode,
                images=images or (),
                summary=fill_summary(len(patches or []), batches or [], len(images or ())),
            )
        )

    @tool
    def generate_table(
        title: str,
        columns: list[str] | None = None,
        rows: list[SummaryRow] | None = None,
        format: Literal["xlsx", "docx"] = "xlsx",
        sheet_name: str = "汇总表",
        notes: str = "",
        missing_items: list[MissingItem] | None = None,
        summary_formulas: dict[int, Literal["SUM", "AVERAGE", "MAX", "MIN", "COUNT"]] | None = None,
        sections: list[dict] | None = None,
        header_text: str = "",
        footer_text: str = "",
        page_numbers: bool = False,
        images: list[ImageEmbed] | None = None,
    ) -> dict:
        """Generate a new Excel/Word table or structured multi-section Word document from scratch.

        For summary tables, provide columns + rows with cited data; optional summary_formulas
        maps zero-based column indexes to Excel formula functions (e.g. {2: "SUM"}).
        For rich multi-section Word documents (format="docx"), provide sections=[{heading?,
        level?, paragraphs?, table?: {columns, rows}, page_break?}], optional header_text,
        footer_text, page_numbers, and images.
        Bind numeric columns to unambiguous quotes using rows[].cell_sources[column_index].
        Derived numeric cells require rows[].derivations[column_index] with arithmetic operation,
        cited inputs, input units, and output unit (cite unit headers with unit_sources).
        """
        return _receipt(
            execute(
                "generate_table",
                ops.create_table,
                title,
                columns or [],
                rows or [],
                format,
                sheet_name,
                notes,
                missing_items=missing_items,
                summary_formulas=summary_formulas,
                sections=sections,
                header_text=header_text,
                footer_text=footer_text,
                page_numbers=page_numbers,
                images=images or (),
                summary=f"{len(sections)} 节" if sections is not None else f"{len(rows or [])} 行",
            )
        )

    @tool
    def save_extraction(fields: list[Patch], title: str = "") -> dict:
        """Persist extracted fields with verbatim citations, optional type and record group.

        Set each field's address to its label. Choose data_type from the evidence if meaningful.
        Direct numbers must occur in the quote. For arithmetic, provide derivation with
        cited numeric inputs, their units, operation and output_unit; otherwise report missing.
        """
        return _receipt(
            execute(
                "save_extraction",
                ops.extract,
                fields,
                title,
                summary=f"{len(fields)} 个字段",
            )
        )

    @tool
    def edit_document(
        document_id: str,
        old: str = "",
        new: str = "",
        paragraph: int | None = None,
        bold: bool | None = None,
        alignment: str | None = None,
        replacements: list[ReplacementPair] | None = None,
        paragraph_end: int | None = None,
        scope: Literal["title", "headings", "body", "all"] | None = None,
        italic: bool | None = None,
        underline: bool | None = None,
        font_name: str | None = None,
        font_size: float | None = None,
        line_spacing: float | None = None,
        first_line_indent_chars: float | None = None,
        append_paragraphs: list[str] | None = None,
        insert_after_paragraph: int | None = None,
        insert_text: str = "",
        replace_addresses: list[str] | None = None,
        base_artifact_id: str | None = None,
        styles: list[StyleRule] | None = None,
        delete_pages: list[int] | None = None,
        keep_pages: list[int] | None = None,
        rotate_pages: dict[int, int] | None = None,
        form_values: dict[str, str] | None = None,
        merge_document_ids: list[str] | None = None,
        delete_paragraphs: list[int] | None = None,
        images: list[ImageEmbed] | None = None,
        adjust_images: list[ImageAdjust] | None = None,
        clone_rows: list[TableRowClone] | None = None,
        delete_table_rows: list[TableRowDelete] | None = None,
        table_layouts: list[TableLayoutRule] | None = None,
        checkboxes: list[CheckboxToggle] | None = None,
        track_changes: list[TrackChange] | None = None,
        delete_rows: list[SheetRowDelete] | None = None,
        rename_sheets: dict[str, str] | None = None,
        copy_sheets: list[SheetCopy] | None = None,
        number_formats: list[NumberFormatRule] | None = None,
        freeze_panes: dict[str, str] | None = None,
        auto_fit: bool = False,
        page_setup: list[PageSetupRule] | None = None,
        export_pdf: bool = False,
    ) -> dict:
        """Publish an edited/converted copy (.docx/.xlsx/.md/.txt/.pdf/images) from instructions.

        Word (.docx): text replacements, insert/append/delete_paragraphs, clone_rows,
        delete_table_rows, table_layouts (column widths, cantSplit), checkboxes (☐/☑),
        track_changes, images, adjust_images (resize/fit_cell/align existing images), and styles.
        Excel (.xlsx): delete_rows (protects headers/formulas), rename_sheets, copy_sheets,
        number_formats, freeze_panes, auto_fit, page_setup (landscape/fitToWidth), and images.
        PDF (.pdf): delete_pages, keep_pages (extract/reorder), rotate_pages (90/180/270),
        form_values (AcroForm fields), and merge_document_ids (.pdf/.docx/.xlsx/images).
        Set export_pdf=true on .docx/.xlsx/images to export a finished PDF (optionally merged
        with merge_document_ids). To continue a copy, pass its base_artifact_id.
        """
        rep_dicts = [r.model_dump() for r in replacements] if replacements else None
        style_dicts = [s.model_dump() for s in styles] if styles else None
        return _receipt(
            execute(
                "edit_document",
                ops.edit,
                document_id,
                old,
                new,
                paragraph,
                bold,
                alignment,
                summary=(
                    f"第 {paragraph + 1} 段"
                    if paragraph is not None
                    else (
                        "导出 PDF"
                        if export_pdf
                        else (f"插图 {len(images)} 张" if images else "")
                    )
                ),
                replacements=rep_dicts,
                paragraph_end=paragraph_end,
                scope=scope,
                italic=italic,
                underline=underline,
                font_name=font_name,
                font_size=font_size,
                line_spacing=line_spacing,
                first_line_indent_chars=first_line_indent_chars,
                append_paragraphs=append_paragraphs,
                insert_after_paragraph=insert_after_paragraph,
                insert_text=insert_text,
                replace_addresses=replace_addresses,
                base_artifact_id=base_artifact_id,
                styles=style_dicts,
                delete_pages=delete_pages,
                keep_pages=keep_pages,
                rotate_pages=rotate_pages,
                form_values=form_values,
                merge_document_ids=merge_document_ids,
                delete_paragraphs=delete_paragraphs,
                images=images,
                adjust_images=adjust_images,
                clone_rows=clone_rows,
                delete_table_rows=delete_table_rows,
                table_layouts=table_layouts,
                checkboxes=checkboxes,
                track_changes=track_changes,
                delete_rows=delete_rows,
                rename_sheets=rename_sheets,
                copy_sheets=copy_sheets,
                number_formats=number_formats,
                freeze_panes=freeze_panes,
                auto_fit=auto_fit,
                page_setup=page_setup,
                export_pdf=export_pdf,
            )
        )

    @tool
    def annotate_document(
        target_id: str,
        annotations: list[AnnotationInput],
        kind: Literal["document", "artifact"] = "document",
        export_copy: bool = True,
    ) -> dict:
        """Add structured comments/annotations to a PDF, Word, Excel, or text document/artifact.

        Anchors each annotation by address (e.g. 'page:1', 'paragraph:2', 'Sheet1!B3') and
        optionally exports a native annotated file copy (PDF sticky/free-text notes, Word comments,
        Excel cell comments).
        """
        return _receipt(
            execute(
                "annotate_document",
                ops.annotate,
                target_id,
                annotations,
                kind=kind,
                export_copy=export_copy,
                summary=f"{len(annotations)} 条批注",
            )
        )

    @tool
    def recall_session(
        conversation_id: str,
        include_artifacts: bool = True,
        include_documents: bool = True,
    ) -> dict:
        """Load turns, artifacts, and referenced document IDs from another workspace session.

        Requires user confirmation on the first call in a session. Use related_sessions from
        task_context to identify the matching conversation_id before calling.
        """
        return execute(
            "recall_session",
            ops.recall_session,
            conversation_id,
            include_artifacts=include_artifacts,
            include_documents=include_documents,
            summary=f"关联会话 {conversation_id[:8]}",
        )

    @tool
    def remember_user_fact(label: str, value: str, category: str = "") -> dict:
        """Propose one durable fact or preference for review.

        Set category to a concise semantic group (e.g. '个人身份', '联系方式',
        '项目信息', '财务收款'). A proposal is not a save.
        """
        return execute(
            "remember_user_fact",
            ops.remember,
            label,
            value,
            category,
            summary="建议保存常用信息",
        )

    registered = [
        list_documents,
        read_document,
        search_sources,
        fill_template,
        generate_table,
        save_extraction,
        edit_document,
        annotate_document,
        recall_session,
        remember_user_fact,
    ]
    for registered_tool in registered:
        registered_tool.handle_tool_error = True
        registered_tool.handle_validation_error = partial(
            validation_error, ops, actor, registered_tool.name
        )
    return registered
