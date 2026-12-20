import re
from collections import defaultdict
from copy import deepcopy

from docx import Document
from docx.text.paragraph import Paragraph

from folio.documents.docx_media import embed_images_in_docx, verify_embedded_images
from folio.documents.docx_read import (
    can_clone_row,
    header_labels,
    is_table_header,
    regular_grid,
    target_text,
    word_slot_spans,
    word_targets,
    writable_row,
)
from folio.documents.metadata import scalar_type, typed_value
from folio.documents.slots import (
    COLON_TAIL_RE,
    continuation_slot,
    edit_metadata,
    multi_revision_span,
    ordered_slots,
    revision_candidates,
    selected_revision,
    slot_number,
    slot_span,
)
from folio.documents.word_text import replace_span, span_runs

_TABLE_CELL = re.compile(r"table:(\d+)/row:(\d+)/cell:(\d+)")


def _assert_writable_word_target(item, address, *, generated=False):
    if not isinstance(item, Paragraph):
        if is_table_header(item._tc.getparent()) or (
            generated and address.startswith("table:0/row:0/")
        ):
            raise ValueError("位置属于受保护的表头，禁止覆盖")
    if item._element.xpath(".//w:fldSimple | .//w:fldChar | .//w:instrText"):
        raise ValueError("位置包含 Word 公式或域，禁止覆盖")


def _resolve_header_columns(labels: list[str], requested: list[str]) -> list[int] | None:
    norm_labels = [re.sub(r"\s+", "", label) for label in labels]
    columns = []
    for req in requested:
        exact = [i for i, label in enumerate(labels) if label == req]
        if len(exact) == 1:
            columns.append(exact[0])
            continue
        if len(exact) > 1:
            columns.append(exact[0])
            continue
        norm_req = re.sub(r"\s+", "", req)
        fuzzy = [i for i, label in enumerate(norm_labels) if label == norm_req]
        if len(fuzzy) != 1:
            return None
        columns.append(fuzzy[0])
    return columns


def batch_patches(doc, batches):
    patches = []
    for batch in batches:
        index = batch["table"]
        if index is None or not 0 <= index < len(doc.tables):
            raise ValueError("Word 行批次须指定有效的 table")
        table = doc.tables[index]
        matrix = regular_grid(table)
        header_row = batch["header_row"]
        if header_row is None:
            header_row = 0
            scan_rows = len(matrix) if matrix is not None else len(table.rows)
            for candidate in range(min(6, scan_rows)):
                cand_cells = (
                    matrix[candidate] if matrix is not None else table.rows[candidate].cells
                )
                if matrix is None and len({cell._tc for cell in cand_cells}) != len(cand_cells):
                    continue
                if _resolve_header_columns(header_labels(cand_cells), batch["headers"]) is not None:
                    header_row = candidate
                    break
        if matrix is not None:
            if not 0 <= header_row < len(matrix):
                raise ValueError("Word 表格存在合并、缺列或无效表头")
            row_cells = matrix[header_row]
        else:
            if not 0 <= header_row < len(table.rows):
                raise ValueError("Word 表格表头行超出范围")
            row_cells = table.rows[header_row].cells
            if len({cell._tc for cell in row_cells}) != len(row_cells):
                raise ValueError("Word 表格表头行存在横向合并，请先指定未合并的表头行")
        labels = header_labels(row_cells)
        columns = _resolve_header_columns(labels, batch["headers"])
        if columns is None:
            raise ValueError(f"列名不存在或不唯一：table:{index}")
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
        if matrix is not None and original_grid is not None:
            if len(matrix[0]) != len(original_grid[0]):
                raise ValueError(f"Word 表格与原模板的规则网格不一致：table:{index}")
            blank_row = writable_row(original_grid[-1])
            header_only = len(original_grid) == 1 and header_labels(original_grid[0])
        else:
            # Merged-header tables: allow cloning when the bottom prototype row is unmerged.
            last_orig = original_table.rows[-1].cells
            last_curr = table.rows[-1].cells
            if (
                len(last_orig) != len(last_curr)
                or len({c._tc for c in last_orig}) != len(last_orig)
                or is_table_header(original_table.rows[-1]._tr)
            ):
                raise ValueError(f"Word 表格与原模板的行结构不一致：table:{index}")
            blank_row = writable_row(last_orig)
            header_only = False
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


def _paragraph_slot(target, placeholder, slot_index=None):
    if slot_index is not None:
        slots = word_slot_spans(target)
        if type(slot_index) is not int or not 0 <= slot_index < len(slots):
            raise ValueError("slot_index 超出原位置的空位范围")
        paragraph, span = slots[slot_index]
        local_index = slot_number(paragraph.text, span)
        return paragraph, slot_span(paragraph.text, placeholder, local_index)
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


def _local_entries(original, paragraph, entries):
    result = []
    for entry in entries:
        candidate, span = _paragraph_slot(
            original, entry.get("placeholder", ""), entry.get("slot_index")
        )
        if candidate._p is paragraph._p:
            result.append(
                {
                    **entry,
                    "slot_index": slot_number(paragraph.text, span),
                    "original_slot_index": entry.get("slot_index"),
                }
            )
    return result


class _DocxRevisions:
    def __init__(self, targets, template, previous, generated):
        self.targets = targets
        self.originals = dict(word_targets(template)) if template is not None else {}
        self.previous = previous
        self.generated = generated

    def candidates(self, address):
        original = self.originals.get(address)
        if original is None:
            return revision_candidates(self.previous, address)
        slots = word_slot_spans(original)
        entries = []
        for entry in revision_candidates(self.previous, address):
            paragraph, span = _paragraph_slot(
                original, entry.get("placeholder", ""), entry.get("slot_index")
            )
            index = next(
                index
                for index, (candidate, bounds) in enumerate(slots)
                if candidate._p is paragraph._p and bounds[0] <= span[0] <= span[1] <= bounds[1]
            )
            entries.append({**entry, "slot_index": index})
        filled = {entry["slot_index"] for entry in entries}
        for index, (paragraph, (start, end)) in enumerate(slots):
            if index not in filled:
                marker = paragraph.text[start:end]
                entries.append(
                    {"slot_index": index, "placeholder": marker, "value": marker, "pending": True}
                )
        return entries

    def slot(self, address, placeholder="", slot_index=None):
        item = self.targets.get(address)
        if item is None:
            raise ValueError("不存在或不可写的位置")
        original = self.originals.get(address)
        prior = selected_revision(
            self.previous,
            address,
            placeholder,
            slot_index=slot_index,
            candidates=self.candidates(address),
        )
        if isinstance(item, Paragraph):
            if prior is None and address not in self.originals:
                raise ValueError("位置属于未填写的正文、页眉或页脚，禁止覆盖")
        _assert_writable_word_target(item, address, generated=self.generated)

        original = self.originals.get(address)
        if prior is not None:
            value = prior["value"]
            kind = prior.get("data_type") or scalar_type(value)
            written = str(value)
            placeholder = prior.get("placeholder", "")
            if original is not None:
                original_paragraph, _ = _paragraph_slot(
                    original, placeholder, prior.get("slot_index")
                )
                original_index = next(
                    index
                    for index, candidate in enumerate(_paragraphs(original))
                    if candidate._p is original_paragraph._p
                )
                paragraphs = _paragraphs(item)
                if original_index >= len(paragraphs):
                    raise ValueError("无法确认原有填写值的位置，禁止覆盖")
                paragraph = paragraphs[original_index]
                entries = _local_entries(
                    original,
                    original_paragraph,
                    self.candidates(address),
                )
                selected = next(
                    entry
                    for entry in entries
                    if entry["original_slot_index"] == prior.get("slot_index")
                )
                span = multi_revision_span(
                    paragraph.text, original_paragraph.text, entries, selected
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
        try:
            entries = revisions.candidates(address)
        except ValueError:
            continue
        choices = entries or [None]
        slots = []
        for entry in choices:
            placeholder = entry.get("placeholder", "") if entry else ""
            try:
                paragraph, (start, end), value, kind = revisions.slot(
                    address, placeholder, entry.get("slot_index") if entry else None
                )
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
                    **(
                        {"slot_index": entry["slot_index"]}
                        if entry and entry.get("slot_index") is not None
                        else {}
                    ),
                    "pending": bool(entry and entry.get("pending")),
                }
            )
        if len(entries) > 1 and slots:
            editable[address] = {"editable": True, "edit_slots": slots}
        elif slots:
            editable[address] = slots[0]
    return editable


def write_docx(
    source,
    target,
    patches,
    batches,
    *,
    original,
    revisions=None,
    generated=False,
    prior_patches=(),
    exemplar_mode: bool = False,
    images: list[dict] | None = None,
):
    doc = Document(source)
    initial_shapes = len(doc.inline_shapes)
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
                _assert_writable_word_target(item, address, generated=generated)
                original_item = originals.get(address, item)
                if patch.get("replace_text"):
                    needle = patch["replace_text"]
                    hits = [
                        (p, m.start(), m.end())
                        for p in _paragraphs(item)
                        for m in re.finditer(re.escape(needle), p.text)
                    ]
                    if len(hits) != 1:
                        raise ValueError("指定的 replace_text 不存在或不唯一")
                    paragraph, start, end = hits[0]
                    patch["slot_index"] = 0
                    patch["placeholder"] = needle
                elif (
                    exemplar_mode
                    and not patch.get("placeholder")
                    and patch.get("slot_index") is None
                    and not word_slot_spans(original_item)
                ):
                    paragraphs = _paragraphs(item)
                    paragraph = next((p for p in paragraphs if p.text.strip()), paragraphs[0])
                    start, end = 0, len(paragraph.text)
                    patch["slot_index"] = 0
                elif (
                    not patch.get("placeholder")
                    and patch.get("slot_index") is None
                    and not word_slot_spans(original_item)
                    and len(
                        colon_hits := [
                            i
                            for i, p in enumerate(_paragraphs(original_item))
                            if COLON_TAIL_RE.search(p.text)
                        ]
                    )
                    == 1
                ):
                    paragraphs = _paragraphs(item)
                    paragraph_index = colon_hits[0]
                    if paragraph_index >= len(paragraphs):
                        raise ValueError("续填段落与原文件不一致")
                    paragraph = paragraphs[paragraph_index]
                    start = end = len(paragraph.text)
                    patch["slot_index"] = 0
                else:
                    original_paragraph, original_span = _paragraph_slot(
                        original_item, patch.get("placeholder", ""), patch.get("slot_index")
                    )
                    paragraph_index = next(
                        index
                        for index, candidate in enumerate(_paragraphs(original_item))
                        if candidate._p is original_paragraph._p
                    )
                    paragraphs = _paragraphs(item)
                    if paragraph_index >= len(paragraphs):
                        raise ValueError("续填段落与原文件不一致")
                    paragraph = paragraphs[paragraph_index]
                    earlier = _local_entries(
                        original_item, original_paragraph, previous_by_address.get(address, [])
                    )
                    (start, end), _ = continuation_slot(
                        original_paragraph.text,
                        paragraph.text,
                        patch.get("placeholder", ""),
                        slot_number(original_paragraph.text, original_span),
                        earlier,
                    )
                    patch["slot_index"] = next(
                        index
                        for index, (candidate, span) in enumerate(word_slot_spans(original_item))
                        if candidate._p is original_paragraph._p
                        and span[0] <= original_span[0] <= original_span[1] <= span[1]
                    )
                    marker = original_paragraph.text[slice(*original_span)]
                    if marker.strip():
                        patch["placeholder"] = marker
            else:
                paragraph, (start, end), _, kind = revisions.slot(
                    address, patch.get("placeholder", ""), patch.get("slot_index")
                )
                patch["data_type"] = kind or scalar_type(patch["value"])
                prior = (
                    selected_revision(
                        previous,
                        address,
                        patch.get("placeholder", ""),
                        slot_index=patch.get("slot_index"),
                        candidates=revisions.candidates(address),
                    )
                    or {}
                )
                if placeholder := prior.get("placeholder"):
                    patch["placeholder"] = placeholder
                if prior.get("slot_index") is not None:
                    patch["slot_index"] = prior["slot_index"]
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
    if images:
        embed_images_in_docx(doc, list(images), generated=generated)
        for spec in images:
            addr = str(spec.get("address") or "").strip()
            if addr and addr != "append" and addr in targets:
                changed.add(addr)
    doc.save(target)
    written = dict(word_targets(Document(target)))
    for address in changed:
        if address not in written or target_text(written[address]) != target_text(targets[address]):
            raise ValueError(f"写入 Word 后回读失败：{address}")
    if images:
        verify_embedded_images(target, initial_shapes + len(images))
    return patches, None
