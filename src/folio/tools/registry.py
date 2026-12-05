from functools import partial
from typing import Annotated, Literal

from langchain_core.tools import tool
from pydantic import Field

from folio.tools.events import record_tool, validation_error
from folio.tools.models import (
    MissingItem,
    MissingTarget,
    Patch,
    ReplacementPair,
    RowBatch,
    SummaryRow,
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
    ) -> dict:
        """Read blocks at a zero-based offset, including offsets returned by search_sources.

        Limit is clamped to 1–100. With include_structure, tables and sheets report header_row,
        next_row (a writable batch start, or null when unavailable), and row_index_base
        (Word: 0, Excel: 1).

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
        missing: list[str] | None = None,
        notices: list[str] | None = None,
        missing_targets: dict[str, list[MissingTarget]] | None = None,
        missing_items: list[MissingItem] | None = None,
    ) -> dict:
        """Fill blank/placeholder locations in a copy of an existing form.

        Supply addressed patches and/or ordered row batches. Use verbatim citations.
        For user text, use document_id=task_input and address=request.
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
        Null skips a value. Continue the same Excel, Word, TXT or Markdown with base_artifact_id
        from the latest successful fill. Read the current structure and use its header_row
        and next_row for the shown header. Excel fills may also report validation.append_start.
        Bind each numeric column to an unambiguous quote via rows[].cell_sources[column_index].
        Prefer missing_items=[{description,targets:[{address,placeholder?,slot_index?}]}] instead
        of the legacy missing/missing_targets pair; do not mix the two forms.
        Blank-cell example: {"description":"Contact needed","targets":[{"address":"Sheet!B2"}]}.
        Multi-slot example: {"description":"Confirm contact","targets":[{"address":"paragraph:0",
        "placeholder":"________","slot_index":1}],"unresolved_conflict":true}.
        placeholder is an EXACT marker already present in the original template, not a field name.
        Omitting missing/items inherits current issues; [] requests removal subject to final-file
        checks. A newly verified write to a bound target can resolve an inherited issue; unresolved
        conflicts and unlocated items remain. notices omitted inherits; [] archives old notices.
        """
        return _receipt(
            execute(
                "fill_template",
                ops.fill,
                template_id,
                patches or [],
                missing,
                notices,
                batches=batches or [],
                base_artifact_id=base_artifact_id,
                missing_targets=missing_targets,
                missing_items=missing_items,
                summary=fill_summary(len(patches or []), batches or []),
            )
        )

    @tool
    def generate_table(
        title: str,
        columns: Annotated[list[str], Field(min_length=1, max_length=30)],
        rows: Annotated[list[SummaryRow], Field(min_length=1, max_length=200)],
        format: Literal["xlsx", "docx"] = "xlsx",
        sheet_name: str = "汇总表",
        notes: str = "",
        missing: list[str] | None = None,
        missing_targets: dict[str, list[MissingTarget]] | None = None,
        missing_items: list[MissingItem] | None = None,
    ) -> dict:
        """Generate a new Excel or Word table without a template, using cited data.

        Bind numeric columns to unambiguous quotes using rows[].cell_sources[column_index].
        Direct numeric cells must match their quotes. Derived numeric cells require
        rows[].derivations[column_index], using zero-based columns/values order, with
        the arithmetic operation, cited numeric inputs, input units and output unit.
        Use missing_targets[description]=[{address,placeholder}] for explicit positions, []
        for items without positions. Addition/subtraction must use identical units; product
        and quotient output units must match unit algebra (dimensionless is '1').
        Cite separate unit headers with inputs[].unit_sources; unit strings alone are not proof.
        Prefer missing_items=[{description,targets:[{address,placeholder?,slot_index?}]}];
        do not mix it with missing/missing_targets. Omit placeholder for a blank cell.
        """
        return _receipt(
            execute(
                "generate_table",
                ops.create_table,
                title,
                columns,
                rows,
                format,
                sheet_name,
                notes,
                missing,
                missing_targets=missing_targets,
                missing_items=missing_items,
                summary=f"{len(rows)} 行",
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
    ) -> dict:
        """Publish an edited/formatted copy of a document (.docx/.md/.txt) from instructions.

        Supports batch text replacements, inserting/appending paragraphs, and DOCX typography:
        font_name ('宋体', '黑体', '微软雅黑'), font_size (pt: 12=小四, 14=四号, 16=三号),
        bold, italic, underline, alignment ('left','center','right','justify'),
        line_spacing (e.g. 1.5), first_line_indent_chars (e.g. 2), targeting either
        paragraph..paragraph_end (zero-based) or scope ('title','headings','body','all').
        Use replace_addresses for replacements limited to specific Word blocks from read_document.
        To continue a copy, pass its base_artifact_id and the original document_id.
        """
        rep_dicts = [r.model_dump() for r in replacements] if replacements else None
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
                summary=f"第 {paragraph + 1} 段" if paragraph is not None else "",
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
            )
        )

    @tool
    def remember_user_fact(label: str, value: str) -> dict:
        """Store a confirmed fact only when the current user explicitly asks to remember it."""
        return execute("remember_user_fact", ops.remember, label, value, summary="本轮常用信息")

    registered = [
        list_documents,
        read_document,
        search_sources,
        fill_template,
        generate_table,
        save_extraction,
        edit_document,
        remember_user_fact,
    ]
    for registered_tool in registered:
        registered_tool.handle_tool_error = True
        registered_tool.handle_validation_error = partial(
            validation_error, ops, actor, registered_tool.name
        )
    return registered
