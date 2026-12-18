"""Media screenshot embedding, multi-format conversion, and edit dispatch for write tools."""

import json
import re
from collections.abc import Sequence
from pathlib import Path

from folio.documents.convert import assemble_pdf
from folio.documents.docx_advanced import generate_rich_docx
from folio.documents.docx_edit import edit_docx
from folio.documents.image_read import IMAGE_FORMATS
from folio.documents.metadata import scalar_type
from folio.documents.pdf_edit import edit_pdf
from folio.documents.render import RENDER_FORMATS, render_document_pages
from folio.documents.text import edit_text
from folio.documents.validation import DocumentValidationError
from folio.documents.xlsx_edit import edit_xlsx
from folio.tools.models import ImageEmbed, Patch
from folio.tools.trace import error_code_for_message
from folio.tools.values import narrow_numeric_sources, verify_patch


def verify_patch_with_path(patch: Patch, cite, path: list):
    try:
        verify_patch(patch, cite)
    except DocumentValidationError:
        raise
    except ValueError as exc:
        raise DocumentValidationError(error_code_for_message(str(exc)), path, str(exc)) from None


def effective_row_sources(row, index: int, value, kind: str):
    if index in row.cell_sources:
        return row.cell_sources[index]
    if kind == "number" and index not in row.derivations:
        return narrow_numeric_sources(value, row.sources)
    return row.sources


def display_name(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", title.strip())[:60]

_EDITABLE_FORMATS = {".docx", ".xlsx", ".txt", ".md", ".pdf"} | IMAGE_FORMATS
_MERGEABLE_FORMATS = {".pdf", ".docx", ".xlsx"} | IMAGE_FORMATS


def resolve_edit_source(
    store, workspace: str, task: str, document_id: str, base_artifact_id: str | None, selected_base
) -> tuple[dict, Path, dict, str | None]:
    """Resolve editable source document or continuation artifact and prior edit metadata."""
    doc = store.document(workspace, document_id, with_blocks=False)
    source = Path(doc["path"])
    if doc["role"] == "archived" or source.suffix.lower() not in _EDITABLE_FORMATS:
        raise ValueError("仅支持修改可用的 .docx、.xlsx、.txt、.md、.pdf 或图片文档")
    earlier_edits = {}
    base_artifact_id = base_artifact_id or selected_base(document_id)
    if base_artifact_id:
        base = store.artifact(workspace, base_artifact_id)
        prior = json.loads(base["report"])
        base_path = Path(base["path"])
        if (
            (prior.get("document_id") or prior.get("template_id")) != document_id
            or prior.get("kind") not in {"document_edit", "template_fill"}
            or base_path.suffix != source.suffix
        ):
            raise ValueError("继续编辑须使用同一资料的已有生成文件")
        source = base_path
        if base["task"] == task and prior["kind"] == "document_edit":
            earlier_edits = prior
    return doc, source, earlier_edits, base_artifact_id


def resolve_image_embeds(
    store,
    workspace: str,
    images: Sequence[ImageEmbed],
    *,
    target_id: str | None = None,
    dpi: int = 150,
) -> tuple[list[dict], list[dict]]:
    """Resolve image files or rendered document/artifact pages into writer specs + provenance."""
    specs: list[dict] = []
    provenance: list[dict] = []
    cache_root = store.root / workspace / "render_cache"
    for item in images:
        if item.source_kind == "document" and target_id and item.source_document_id == target_id:
            raise ValueError("不能引用目标表单自身作为插图来源")
        if item.source_kind == "artifact":
            record = store.artifact(workspace, item.source_document_id)
            path = Path(record["path"])
            name = record["name"]
        else:
            record = store.document(workspace, item.source_document_id, with_blocks=False)
            if record["role"] == "archived":
                raise ValueError(f"无法引用已归档文档作为插图来源：{record['name']}")
            path = Path(record["path"])
            name = record["name"]

        suffix = path.suffix.lower()
        if suffix in IMAGE_FORMATS:
            if item.page != 1:
                raise ValueError(f"图片文件仅包含第 1 页：{name}")
            image_path = path
        elif suffix in RENDER_FORMATS:
            pages = render_document_pages(
                path, cache_root, dpi=dpi, max_pages=max(20, item.page)
            )
            if not 1 <= item.page <= len(pages):
                raise ValueError(f"插图页码超出范围：{item.page}（共 {len(pages)} 页）")
            image_path = pages[item.page - 1]
        else:
            raise ValueError(f"不支持截取页面插图的文件类型：{name}")

        specs.append(
            {
                "image_path": image_path,
                "address": item.address,
                "width_cm": item.width_cm,
                "caption": item.caption,
                "replace_placeholder": item.replace_placeholder,
                "page_break_before": item.page_break_before,
                "source_label": name if suffix in IMAGE_FORMATS else f"{name} 第 {item.page} 页",
            }
        )
        provenance.append(
            {
                "source_document_id": item.source_document_id,
                "source_kind": item.source_kind,
                "source_name": name,
                "page": item.page,
                "address": item.address or "append",
                "caption": item.caption,
            }
        )
    return specs, provenance


def resolve_pdf_merges(
    store, workspace: str, merge_document_ids: Sequence[str], *, target_id: str
) -> list[tuple[Path, str]]:
    """Validate and resolve workspace documents (.pdf/.docx/.xlsx/images) to append into PDF."""
    merges: list[tuple[Path, str]] = []
    for doc_id in merge_document_ids:
        doc = store.document(workspace, doc_id, with_blocks=False)
        if doc["role"] == "archived":
            raise ValueError(f"无法合并已归档文档：{doc['name']}")
        path = Path(doc["path"])
        if path.suffix.lower() not in _MERGEABLE_FORMATS:
            raise ValueError(f"不支持合并为 PDF 的文件类型：{doc['name']}")
        merges.append((path, doc["name"]))
    return merges


def _has_docx_edits(
    pairs, paragraph, bold, alignment, append_paragraphs, styles, delete_paragraphs,
    images, adjust_images, clone_rows, delete_table_rows, table_layouts, checkboxes,
    track_changes, options,
) -> bool:
    return bool(
        pairs or append_paragraphs or styles or delete_paragraphs or images or adjust_images
        or clone_rows or delete_table_rows or table_layouts or checkboxes or track_changes
        or any(
            v is not None and v != ""
            for v in (paragraph, bold, alignment, *options.values())
        )
    )


def _has_xlsx_edits(
    delete_rows, rename_sheets, copy_sheets, number_formats, freeze_panes,
    auto_fit, images, page_setup,
) -> bool:
    return bool(
        delete_rows or rename_sheets or copy_sheets or number_formats
        or freeze_panes or auto_fit or images or page_setup
    )


def _dump_list(items) -> list[dict] | None:
    if not items:
        return None
    return [item.model_dump() if hasattr(item, "model_dump") else dict(item) for item in items]


def apply_document_edit(
    store,
    workspace: str,
    document_id: str,
    doc_name: str,
    source: Path,
    output: Path,
    *,
    pairs: list[tuple[str, str]],
    paragraph: int | None,
    bold: bool | None,
    alignment: str | None,
    append_paragraphs: list[str] | None,
    styles: list[dict] | None,
    delete_pages: list[int] | None,
    keep_pages: list[int] | None,
    merge_document_ids: Sequence[str] | None,
    delete_paragraphs: list[int] | None,
    images: Sequence[ImageEmbed] | None,
    export_pdf: bool = False,
    options: dict,
) -> tuple[list[str], int, list[dict]]:
    """Dispatch edit_document across .pdf, .docx, .xlsx, images, text, and PDF export."""
    opts = dict(options)
    rotate_pages = opts.pop("rotate_pages", None)
    form_values = opts.pop("form_values", None)
    adjust_images = opts.pop("adjust_images", None)
    clone_rows = opts.pop("clone_rows", None)
    delete_table_rows = opts.pop("delete_table_rows", None)
    table_layouts = opts.pop("table_layouts", None)
    checkboxes = opts.pop("checkboxes", None)
    track_changes = opts.pop("track_changes", None)
    delete_rows = opts.pop("delete_rows", None)
    rename_sheets = opts.pop("rename_sheets", None)
    copy_sheets = opts.pop("copy_sheets", None)
    number_formats = opts.pop("number_formats", None)
    freeze_panes = opts.pop("freeze_panes", None)
    auto_fit = bool(opts.pop("auto_fit", False))
    page_setup = opts.pop("page_setup", None)
    options = opts
    suffix = source.suffix.lower()
    merge_paths = (
        resolve_pdf_merges(store, workspace, merge_document_ids, target_id=document_id)
        if merge_document_ids
        else None
    )

    if export_pdf and suffix != ".pdf":
        if suffix not in {".docx", ".xlsx"} | IMAGE_FORMATS:
            raise ValueError("export_pdf 仅支持 .docx、.xlsx 与图片文件")
        ops: list[str] = []
        count = 0
        image_records: list[dict] = []
        staged_path: Path | None = None
        source_for_pdf = source
        try:
            if suffix == ".docx" and _has_docx_edits(
                pairs, paragraph, bold, alignment, append_paragraphs, styles,
                delete_paragraphs, images, adjust_images, clone_rows, delete_table_rows,
                table_layouts, checkboxes, track_changes, options,
            ):
                staged_path = output.with_suffix(".staged.docx")
                ops, count, image_records = apply_document_edit(
                    store, workspace, document_id, doc_name, source, staged_path,
                    pairs=pairs, paragraph=paragraph, bold=bold, alignment=alignment,
                    append_paragraphs=append_paragraphs, styles=styles,
                    delete_pages=None, keep_pages=None,
                    merge_document_ids=None, delete_paragraphs=delete_paragraphs, images=images,
                    export_pdf=False,
                    options={
                        **options,
                        "adjust_images": adjust_images,
                        "clone_rows": clone_rows,
                        "delete_table_rows": delete_table_rows,
                        "table_layouts": table_layouts,
                        "checkboxes": checkboxes,
                        "track_changes": track_changes,
                    },
                )
                source_for_pdf = staged_path
            elif suffix == ".xlsx" and _has_xlsx_edits(
                delete_rows, rename_sheets, copy_sheets, number_formats,
                freeze_panes, auto_fit, images, page_setup,
            ):
                staged_path = output.with_suffix(".staged.xlsx")
                ops, count, image_records = apply_document_edit(
                    store, workspace, document_id, doc_name, source, staged_path,
                    pairs=[], paragraph=None, bold=None, alignment=None,
                    append_paragraphs=None, styles=None, delete_pages=None, keep_pages=None,
                    merge_document_ids=None,
                    delete_paragraphs=None, images=images, export_pdf=False,
                    options={
                        "delete_rows": delete_rows,
                        "rename_sheets": rename_sheets,
                        "copy_sheets": copy_sheets,
                        "number_formats": number_formats,
                        "freeze_panes": freeze_panes,
                        "auto_fit": auto_fit,
                        "page_setup": page_setup,
                    },
                )
                source_for_pdf = staged_path

            sources = [(source_for_pdf, doc_name, keep_pages)] + [
                (mp, mn, None) for mp, mn in (merge_paths or ())
            ]
            pdf_ops, _ = assemble_pdf(sources, output)
            return [*ops, *pdf_ops], count, image_records
        finally:
            if staged_path is not None:
                staged_path.unlink(missing_ok=True)

    if suffix == ".pdf":
        if (
            pairs or styles or append_paragraphs or images or adjust_images or delete_paragraphs
            or clone_rows or delete_table_rows or table_layouts or checkboxes or track_changes
            or delete_rows or rename_sheets or copy_sheets or number_formats
            or freeze_panes or auto_fit or page_setup
            or any(
                v is not None and v != "" for v in (paragraph, bold, alignment, *options.values())
            )
        ):
            raise ValueError(
                "PDF 编辑支持 delete_pages、keep_pages、rotate_pages、"
                "form_values 与 merge_document_ids"
            )
        operations, count = edit_pdf(
            source, output, delete_pages=delete_pages, keep_pages=keep_pages,
            rotate_pages=rotate_pages, form_values=form_values, merge_paths=merge_paths,
        )
        return operations, count, []

    if suffix == ".docx":
        if (
            delete_pages or keep_pages is not None or rotate_pages or form_values
            or merge_document_ids or delete_rows or rename_sheets or copy_sheets
            or number_formats or freeze_panes or auto_fit or page_setup
        ):
            raise ValueError(
                "Word 文档不支持 PDF/Excel 专属参数（如需转 PDF 并合并请传 export_pdf=true）"
            )
        image_specs, image_records = (
            resolve_image_embeds(store, workspace, images, target_id=document_id)
            if images
            else (None, [])
        )
        operations, count = edit_docx(
            source, output, pairs, paragraph=paragraph, bold=bold, alignment=alignment,
            append_paragraphs=append_paragraphs, delete_paragraphs=delete_paragraphs,
            images=image_specs, adjust_images=_dump_list(adjust_images),
            clone_rows=_dump_list(clone_rows),
            delete_table_rows_spec=_dump_list(delete_table_rows),
            table_layouts=_dump_list(table_layouts),
            checkboxes=_dump_list(checkboxes), track_changes=_dump_list(track_changes),
            styles=styles, **options,
        )
        return operations, count, image_records

    if suffix == ".xlsx":
        if (
            pairs or styles or append_paragraphs or delete_paragraphs or adjust_images
            or clone_rows or delete_table_rows or table_layouts or checkboxes or track_changes
            or delete_pages or keep_pages is not None or rotate_pages or form_values
            or merge_document_ids
            or any(
                v is not None and v != "" for v in (paragraph, bold, alignment, *options.values())
            )
        ):
            raise ValueError(
                "Excel 支持 delete_rows、rename_sheets、copy_sheets、number_formats、"
                "freeze_panes、auto_fit、page_setup、images 与 export_pdf"
            )
        image_specs, image_records = (
            resolve_image_embeds(store, workspace, images, target_id=document_id)
            if images
            else (None, [])
        )
        operations, count = edit_xlsx(
            source, output, delete_rows=_dump_list(delete_rows),
            rename_sheets=rename_sheets, copy_sheets=_dump_list(copy_sheets),
            number_formats=_dump_list(number_formats), freeze_panes=freeze_panes,
            auto_fit=auto_fit, images=image_specs, page_setup=_dump_list(page_setup),
        )
        return operations, count, image_records

    if suffix in IMAGE_FORMATS:
        raise ValueError(
            "图片文件可通过 export_pdf=true 转为 PDF，或通过 images 参数嵌入 Word/Excel"
        )

    if (
        styles or delete_pages or keep_pages is not None or rotate_pages or form_values
        or merge_document_ids or images or adjust_images or delete_paragraphs or clone_rows
        or delete_table_rows or table_layouts or checkboxes or track_changes or delete_rows
        or rename_sheets or copy_sheets or number_formats or freeze_panes or auto_fit
        or page_setup
        or any(v is not None and v != "" for v in (paragraph, bold, alignment, *options.values()))
    ):
        raise ValueError("纯文本文件支持文字替换和文末追加")
    operations, count = edit_text(source, output, pairs, append_paragraphs)
    return operations, count, []


def create_rich_docx_file(
    store,
    workspace: str,
    output: Path,
    *,
    title: str,
    sections: list[dict],
    header_text: str = "",
    footer_text: str = "",
    page_numbers: bool = False,
    images: Sequence[ImageEmbed] = (),
) -> list[dict]:
    """Build a structured multi-section Word document and return image provenance."""
    image_specs, image_records = (
        resolve_image_embeds(store, workspace, images) if images else (None, [])
    )
    generate_rich_docx(
        output,
        title=title,
        sections=sections,
        header_text=header_text,
        footer_text=footer_text,
        page_numbers=page_numbers,
        image_specs=image_specs,
    )
    return image_records


def build_extraction_payload(
    store, workspace: str, cite, fields: list[Patch], title: str
) -> tuple[dict, list[dict], str]:
    """Verify extracted fields and build the JSON report, DB records, and display filename."""
    enriched_fields = []
    db_records = []
    doc_names = {d["id"]: d["name"] for d in store.documents(workspace)}
    for field in fields:
        dtype = field.data_type or scalar_type(field.value)
        verify_patch(field, cite)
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
    name = f"{display_name(title)} · 提取结果.json" if title.strip() else "提取结果.json"
    return report, db_records, name
