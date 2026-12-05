import re
from collections import defaultdict
from copy import deepcopy

from docx import Document
from docx.text.paragraph import Paragraph

from folio.documents.docx_read import (
    can_clone_row,
    header_labels,
    is_table_header,
    regular_grid,
    target_text,
    word_targets,
    writable_row,
)
from folio.documents.metadata import scalar_type, typed_value
from folio.documents.slots import (
    check_remaining_slot,
    edit_metadata,
    multi_revision_span,
    ordered_slots,
    revision_candidates,
    revision_span,
    selected_revision,
    slot_span,
)
from folio.documents.word_text import replace_span, span_runs

_TABLE_CELL = re.compile(r"table:(\d+)/row:(\d+)/cell:(\d+)")


def batch_patches(doc, batches):
    patches = []
    for batch in batches:
        index = batch["table"]
        if index is None or not 0 <= index < len(doc.tables):
            raise ValueError("Word 行批次须指定有效的 table")
        matrix = regular_grid(doc.tables[index])
        header_row = batch["header_row"] if batch["header_row"] is not None else 0
        if not matrix or not 0 <= header_row < len(matrix):
            raise ValueError("Word 表格存在合并、缺列或无效表头")
        labels = header_labels(matrix[header_row])
        if any(label not in labels for label in batch["headers"]):
            raise ValueError(f"列名不存在或不唯一：table:{index}")
        columns = [labels.index(label) for label in batch["headers"]]
        if batch["start_row"] <= header_row:
            raise ValueError("填写行必须在表头下方")
        for row_index, record in enumerate(batch["rows"], batch["start_row"]):
            for index_in_row, (column, value) in enumerate(
                zip(columns, record["values"], strict=True)
            ):
                if value is not None:
                    patches.append(
                        {
                            "address": f"table:{index}/row:{row_index}/cell:{column}",
                            "value": value,
                            "data_type": batch["column_types"].get(labels[column], ""),
                            "sources": record.get("cell_sources", {}).get(
                                index_in_row,
                                record.get("cell_sources", {}).get(
                                    str(index_in_row), record["sources"]
                                ),
                            ),
                            **(
                                {"derivation": derivation}
                                if (
                                    derivation := record.get("derivations", {}).get(
                                        index_in_row,
                                        record.get("derivations", {}).get(str(index_in_row)),
                                    )
                                )
                                else {}
                            ),
                        }
                    )
    return patches


def _expand_tables(doc, template, patches):
    requested = defaultdict(set)
    tables = doc.tables
    for patch in patches:
        match = _TABLE_CELL.fullmatch(patch["address"])
        if not match:
            continue
        index, row, col = map(int, match.groups())
        if index < len(tables) and row >= len(tables[index].rows):
            if col >= len(tables[index].columns):
                raise ValueError(f"不存在的位置：{patch['address']}")
            requested[index].add(row)
    for index, rows in requested.items():
        table = tables[index]
        matrix = regular_grid(table)
        count = len(table.rows)
        original_table = template.tables[index]
        original_grid = matrix if template is doc else regular_grid(original_table)
        if not matrix or not original_grid or len(matrix[0]) != len(original_grid[0]):
            raise ValueError(f"Word 表格与原模板的规则网格不一致：table:{index}")
        blank_row = writable_row(original_grid[-1])
        header_only = len(original_grid) == 1 and header_labels(original_grid[0])
        if not (blank_row or header_only):
            raise ValueError(f"Word 表格没有可安全扩展的空白行或表头：table:{index}")
        if min(rows) != count or len(rows) != max(rows) - count + 1 or len(rows) > 1000:
            raise ValueError(f"追加行须紧接表格且连续：table:{index}")
        if blank_row:
            prototype = original_table.rows[-1]
            if not can_clone_row(prototype):
                raise ValueError(f"含嵌套表格或文档对象的行不能复制：table:{index}")
            for _ in rows:
                table._tbl.append(deepcopy(prototype._tr))
        else:
            for _ in rows:
                table.add_row()


def _paragraph_slot(target, placeholder):
    if isinstance(target, Paragraph):
        return target, slot_span(target.text, placeholder)
    if all(not paragraph.text.strip() for paragraph in target.paragraphs):
        paragraph = target.paragraphs[0]
        return paragraph, slot_span(paragraph.text, placeholder)
    candidates = []
    for paragraph in target.paragraphs:
        if not paragraph.text.strip():
            continue
        try:
            candidates.append((paragraph, slot_span(paragraph.text, placeholder)))
        except ValueError:
            continue
    if len(candidates) != 1:
        raise ValueError("位置包含原有内容或占位符不唯一，禁止覆盖")
    return candidates[0]


def _paragraphs(item):
    return [item] if isinstance(item, Paragraph) else item.paragraphs


class _DocxRevisions:
    def __init__(self, targets, template, previous, generated):
        self.targets = targets
        self.originals = dict(word_targets(template)) if template is not None else {}
        self.previous = previous
        self.generated = generated

    def slot(self, address, placeholder=""):
        item = self.targets.get(address)
        if item is None:
            raise ValueError("不存在或不可写的位置")
        original = self.originals.get(address)
        prior = selected_revision(
            self.previous,
            address,
            placeholder,
            original=target_text(original) if original is not None else None,
        )
        if isinstance(item, Paragraph):
            if prior is None and address not in self.originals:
                raise ValueError("位置属于未填写的正文、页眉或页脚，禁止覆盖")
        elif is_table_header(item._tc.getparent()) or (
            self.generated and address.startswith("table:0/row:0/")
        ):
            raise ValueError("位置属于受保护的表头，禁止覆盖")
        if item._element.xpath(".//w:fldSimple | .//w:fldChar | .//w:instrText"):
            raise ValueError("位置包含 Word 公式或域，禁止覆盖")

        original = self.originals.get(address)
        if prior is not None:
            value = prior["value"]
            kind = prior.get("data_type") or scalar_type(value)
            written = str(value)
            placeholder = prior.get("placeholder", "")
            if original is not None:
                original_paragraph, _ = _paragraph_slot(original, placeholder)
                original_index = next(
                    index
                    for index, candidate in enumerate(_paragraphs(original))
                    if candidate._p is original_paragraph._p
                )
                paragraphs = _paragraphs(item)
                if original_index >= len(paragraphs):
                    raise ValueError("无法确认原有填写值的位置，禁止覆盖")
                paragraph = paragraphs[original_index]
                entries = []
                for entry in revision_candidates(self.previous, address, target_text(original)):
                    candidate, _ = _paragraph_slot(original, entry.get("placeholder", ""))
                    if candidate._p is original_paragraph._p:
                        entries.append(entry)
                span = (
                    multi_revision_span(paragraph.text, original_paragraph.text, entries, prior)
                    if len(entries) > 1
                    else revision_span(
                        paragraph.text, written, original_paragraph.text, placeholder
                    )
                )
            else:
                candidates = [p for p in _paragraphs(item) if p.text == written]
                if len(candidates) != 1:
                    raise ValueError("无法确认原有填写值的位置，禁止覆盖")
                (paragraph,) = candidates
                span = 0, len(written)
        else:
            if original is not None and target_text(original) != target_text(item):
                raise ValueError("位置与原待填表格不一致，禁止覆盖")
            paragraph, span = _paragraph_slot(item, "")
            value, kind = "", ""
        span_runs(paragraph, *span)
        return paragraph, span, "" if prior and prior.get("pending") else value, kind


def docx_editable_cells(source, original, previous, generated, addresses):
    revisions = _DocxRevisions(
        dict(word_targets(Document(source))),
        Document(original) if original is not None else None,
        previous,
        generated,
    )
    editable = {}
    for address in addresses:
        original_item = revisions.originals.get(address)
        entries = revision_candidates(
            previous, address, target_text(original_item) if original_item is not None else None
        )
        choices = entries if len(entries) > 1 else [None]
        slots = []
        for entry in choices:
            placeholder = entry.get("placeholder", "") if entry else ""
            try:
                paragraph, (start, end), value, kind = revisions.slot(address, placeholder)
            except ValueError:
                continue
            paragraphs = _paragraphs(revisions.targets[address])
            index = next(
                i for i, candidate in enumerate(paragraphs) if candidate._p is paragraph._p
            )
            prefix = "\n".join([*(p.text for p in paragraphs[:index]), paragraph.text[:start]])
            suffix = "\n".join([paragraph.text[end:], *(p.text for p in paragraphs[index + 1 :])])
            slots.append(
                {
                    **edit_metadata(value, kind, prefix, suffix),
                    "placeholder": placeholder,
                    "pending": bool(entry and entry.get("pending")),
                }
            )
        if len(entries) > 1 and slots:
            editable[address] = {"editable": True, "edit_slots": slots}
        elif slots:
            editable[address] = slots[0]
    return editable


def write_docx(
    source, target, patches, batches, *, original, revisions=None, generated=False, prior_patches=()
):
    doc = Document(source)
    previous_by_address = defaultdict(list)
    for patch in prior_patches:
        previous_by_address[patch["address"]].append(patch)
    originals = {}
    if revisions is None:
        template = doc if source == original else Document(original)
        if len(doc.tables) != len(template.tables):
            raise ValueError("续填 Word 产物的表格数量与原模板不一致")
        patches = [*patches, *batch_patches(doc, batches)]
        _expand_tables(doc, template, patches)
        if previous_by_address:
            originals = dict(word_targets(template))
    targets = dict(word_targets(doc))
    if revisions is not None:
        previous = revisions
        revisions = _DocxRevisions(
            targets, Document(original) if original is not None else None, previous, generated
        )
    planned = defaultdict(list)
    changed = set()
    for patch in patches:
        address = patch["address"]
        if address not in targets:
            raise ValueError(f"不存在或不可写的位置：{address}")
        item = targets[address]
        try:
            if revisions is None:
                paragraph, (start, end) = _paragraph_slot(item, patch.get("placeholder", ""))
                marker = paragraph.text[start:end]
                if marker.strip():
                    patch["placeholder"] = marker
                if prior := previous_by_address.get(address):
                    if address not in originals:
                        raise ValueError("禁止覆盖已有产物中的已填写位置")
                    offset = 0
                    for p in _paragraphs(item):
                        if p._p is paragraph._p:
                            break
                        offset += len(p.text) + 1
                    check_remaining_slot(
                        originals[address].text,
                        item.text,
                        (offset + start, offset + end),
                        [(p.get("placeholder", ""), str(p["value"])) for p in prior],
                    )
            else:
                paragraph, (start, end), _, kind = revisions.slot(
                    address, patch.get("placeholder", "")
                )
                patch["data_type"] = kind or scalar_type(patch["value"])
                original_item = revisions.originals.get(address)
                prior = (
                    selected_revision(
                        previous,
                        address,
                        patch.get("placeholder", ""),
                        original=target_text(original_item) if original_item is not None else None,
                    )
                    or {}
                )
                if placeholder := prior.get("placeholder"):
                    patch["placeholder"] = placeholder
            typed_value(patch["value"], patch.get("data_type"), address)
            planned[address, paragraph._p].append(((start, end), (paragraph, str(patch["value"]))))
            changed.add(address)
        except ValueError as exc:
            raise ValueError(f"{exc}：{address}") from exc
    for (address, _), entries in planned.items():
        for (start, end), (paragraph, value) in ordered_slots(entries, address):
            text = paragraph.text
            replace_span(paragraph, start, end, value)
            if paragraph.text != text[:start] + value + text[end:]:
                raise ValueError(f"Word 文字写入校验失败：{address}")
    doc.save(target)
    written = dict(word_targets(Document(target)))
    for address in changed:
        if address not in written or target_text(written[address]) != target_text(targets[address]):
            raise ValueError(f"写入 Word 后回读失败：{address}")
    return patches, None
