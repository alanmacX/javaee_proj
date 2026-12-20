import math
import re
from collections import defaultdict
from contextlib import ExitStack, closing
from copy import copy
from datetime import datetime

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.cell.rich_text import CellRichText
from openpyxl.styles.numbers import is_date_format
from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import coordinate_to_tuple
from openpyxl.worksheet.cell_range import CellRange

from folio.documents.metadata import scalar_type, typed_value
from folio.documents.slots import (
    COLON_TAIL_RE,
    continuation_slot,
    edit_metadata,
    multi_revision_span,
    ordered_slots,
    placeholder_spans,
    revision_candidates,
    revision_entries,
    revision_span,
    selected_revision,
    slot_span,
    writable,
)
from folio.documents.xlsx_edit import embed_images_in_xlsx
from folio.documents.xlsx_read import (
    EXCEL_ADDR_RE,
    EXCEL_COLUMNS,
    EXCEL_ROWS,
    append_headers,
    formula_ranges,
    populated_rows,
)


def _header_layouts(book):
    return {
        sheet.title: layout
        for sheet in book
        if (layout := append_headers(sheet, populated_rows(sheet))) is not None
    }


def _batch_patches(book, batches, layouts):
    patches, expected_cells, expected_rows = [], set(), set()
    for batch in batches:
        title = batch["sheet"]
        if title not in book.sheetnames:
            raise ValueError(f"工作表不存在：{title}")
        sheet = book[title]
        rows_map = populated_rows(sheet)
        header_row = batch["header_row"]
        if header_row is None:
            if title in layouts:
                header_row = layouts[title][0]
            else:
                header_row = 1
                req_norm = [re.sub(r"\s+", "", str(label)) for label in batch["headers"]]
                for candidate in sorted(rows_map)[:6]:
                    cand_cells = rows_map[candidate]
                    cand_texts = [
                        (col, str(val))
                        for col, val in cand_cells.items()
                        if not writable(val) and sheet.cell(candidate, col).data_type != "f"
                    ]
                    exact_vals = {val for _, val in cand_texts}
                    norm_vals = {re.sub(r"\s+", "", val) for _, val in cand_texts}
                    if all(
                        label in exact_vals or norm in norm_vals
                        for label, norm in zip(batch["headers"], req_norm, strict=True)
                    ):
                        header_row = candidate
                        break
        if not 1 <= header_row < batch["start_row"] <= EXCEL_ROWS:
            raise ValueError("填写行必须在有效表头下方")
        if title in layouts and header_row != layouts[title][0]:
            raise ValueError(f"表头行与原模板不一致：{title}")
        header_cells = rows_map.get(header_row, {})
        columns = []
        for label in batch["headers"]:
            matches = [
                col
                for col, value in header_cells.items()
                if value == label
                and not writable(label)
                and sheet.cell(header_row, col).data_type != "f"
            ]
            if len(matches) != 1:
                norm_label = re.sub(r"\s+", "", str(label))
                matches = [
                    col
                    for col, value in header_cells.items()
                    if re.sub(r"\s+", "", str(value)) == norm_label
                    and not writable(label)
                    and sheet.cell(header_row, col).data_type != "f"
                ]
            if len(matches) != 1:
                raise ValueError(f"列名不存在或不唯一：{title}!{label}")
            columns.append(matches[0])
        required = layouts[title][1] if title in layouts else columns
        for row, record in enumerate(batch["rows"], batch["start_row"]):
            expected_rows.add((title, row))
            expected_cells.update(f"{title}!{get_column_letter(col)}{row}" for col in required)
            for index, (label, col, value) in enumerate(
                zip(batch["headers"], columns, record["values"], strict=True)
            ):
                if value is not None:
                    patches.append(
                        {
                            "address": f"{title}!{get_column_letter(col)}{row}",
                            "value": value,
                            "sources": record.get("cell_sources", {}).get(
                                index,
                                record.get("cell_sources", {}).get(str(index), record["sources"]),
                            ),
                            "data_type": batch["column_types"].get(label, ""),
                            **(
                                {"derivation": derivation}
                                if (
                                    derivation := record.get("derivations", {}).get(
                                        index, record.get("derivations", {}).get(str(index))
                                    )
                                )
                                else {}
                            ),
                        }
                    )
    return patches, expected_cells, expected_rows


def _replace_rich(text, start, end, value):
    parts = []
    offset = 0
    inserted = False
    for block in text:
        content = str(block)
        stop = offset + len(content)
        if stop > start and offset < end or (start == end and not inserted and stop >= start):
            left = max(0, start - offset)
            right = max(0, end - offset)
            content = content[:left] + ("" if inserted else value) + content[right:]
            inserted = True
        if content:
            if isinstance(block, str):
                parts.append(content)
            else:
                updated = copy(block)
                updated.text = content
                parts.append(updated)
        offset = stop
    if not inserted:
        return value
    if not parts or all(isinstance(part, str) for part in parts):
        return "".join(parts)
    return CellRichText(parts)


def _set_value(cell, patch, span, rich_template=None):
    original = "" if cell.value is None else str(cell.value)
    address = patch["address"]
    start, end = span
    value = typed_value(patch["value"], patch.get("data_type"), address)
    inline_text = str(patch["value"]) if isinstance(value, datetime) else str(value)
    if rich_template is not None:
        start, end = slot_span(
            str(rich_template), patch.get("placeholder", ""), patch.get("slot_index")
        )
        value = _replace_rich(rich_template, start, end, inline_text)
    elif isinstance(cell.value, CellRichText):
        value = _replace_rich(cell.value, start, end, inline_text)
    elif (start, end) != (0, len(original)):
        value = original[:start] + inline_text + original[end:]
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"
    if isinstance(value, datetime) and cell.number_format == "General":
        cell.number_format = "yyyy-mm-dd"
    return value


def _coordinates(address, book):
    match = EXCEL_ADDR_RE.fullmatch(address)
    if not match or match["sheet"] not in book.sheetnames:
        raise ValueError(f"不存在的位置：{address}")
    coordinate = f"{match['col'].upper()}{match['row']}"
    row, col = coordinate_to_tuple(coordinate)
    if not (1 <= row <= EXCEL_ROWS and 1 <= col <= EXCEL_COLUMNS):
        raise ValueError(f"超出 Excel 行列范围：{address}")
    return book[match["sheet"]], row, col


def _contains(regions, row, col):
    return any(
        region.min_row <= row <= region.max_row and region.min_col <= col <= region.max_col
        for region in regions
    )


def _cell_text(cell):
    return "" if cell is None or cell.value is None else str(cell.value)


def _effective_style(sheet, cell, row, col):
    if cell is not None and cell._style is not None:
        return cell._style
    dimension = sheet.row_dimensions.get(row)
    if dimension is not None and dimension._style is not None:
        return dimension._style
    for dimension in sheet.column_dimensions.values():
        if (
            dimension.min is not None
            and dimension.max is not None
            and dimension.min <= col <= dimension.max
            and dimension._style is not None
        ):
            return dimension._style
    return None


def _locked(sheet, cell, row, col):
    style = _effective_style(sheet, cell, row, col)
    protection = sheet.parent._protections[style.protectionId if style is not None else 0]
    return sheet.protection.sheet and protection.locked


class _XlsxRevisions:
    def __init__(self, book, template, previous, generated):
        self.template = template
        self.previous = previous
        self.generated = generated
        self.formulas = {sheet.title: formula_ranges(sheet) for sheet in book}
        self.headers = {
            sheet.title: [
                CellRange(
                    min_row=region.min_row,
                    max_row=region.min_row + table.headerRowCount - 1,
                    min_col=region.min_col,
                    max_col=region.max_col,
                )
                for table in sheet.tables.values()
                if table.headerRowCount and (region := CellRange(table.ref))
            ]
            for sheet in book
        }
        self.bounds = {}
        for sheet in book:
            rows = populated_rows(sheet)
            self.bounds[sheet.title] = (
                min(rows, default=1),
                max(rows, default=1),
                max(map(max, rows.values()), default=1),
            )

    def original_cell(self, sheet, row, col):
        if self.template is not None and sheet.title in self.template.sheetnames:
            return self.template[sheet.title]._cells.get((row, col))
        return None

    def slot(self, sheet, row, col, address, placeholder="", slot_index=None):
        cell = sheet._cells.get((row, col))
        first, last, width = self.bounds[sheet.title]
        if cell is None and (not first <= row <= last or col > width):
            raise ValueError("不存在的位置")
        if (
            (self.generated and row <= 2)
            or _contains(self.headers[sheet.title], row, col)
            or _locked(sheet, cell, row, col)
        ):
            raise ValueError("位置属于受保护的表头或单元格，禁止覆盖")
        if (
            isinstance(cell, MergedCell)
            or (cell is not None and cell.data_type == "f")
            or _contains(self.formulas[sheet.title], row, col)
        ):
            raise ValueError("位置包含公式或为合并从属单元格，禁止覆盖")
        text = _cell_text(cell)
        original_cell = self.original_cell(sheet, row, col)
        original = _cell_text(original_cell) if original_cell is not None else None
        if prior := selected_revision(
            self.previous, address, placeholder, original=original, slot_index=slot_index
        ):
            value = prior["value"]
            kind = prior.get("data_type") or scalar_type(value)
            written = typed_value(value, kind, address)
            expected = text if cell is not None and same_cell_value(cell, written) else str(written)
            entries = revision_candidates(self.previous, address, original)
            span = (
                multi_revision_span(
                    text,
                    original,
                    entries,
                    prior,
                    lambda entry: str(typed_value(entry["value"], entry.get("data_type"), address)),
                )
                if len(entries) > 1
                else revision_span(text, expected, original, prior.get("placeholder", ""))
            )
            if prior.get("pending"):
                kind = "date" if cell is not None and is_date_format(cell.number_format) else ""
                return span, "", kind
            return span, value, kind
        if original is not None and original != text:
            raise ValueError("位置与原待填表格不一致，禁止覆盖")
        kind = "date" if cell is not None and is_date_format(cell.number_format) else ""
        return slot_span(text), "", kind


def _load_template(resources, original):
    return (
        resources.enter_context(closing(load_workbook(original, rich_text=True)))
        if original is not None
        else None
    )


def xlsx_editable_cells(source, original, previous, generated, addresses):
    editable = {}
    with ExitStack() as resources:
        book = resources.enter_context(closing(load_workbook(source, rich_text=True)))
        revisions = _XlsxRevisions(book, _load_template(resources, original), previous, generated)
        for address in addresses:
            try:
                sheet, row, col = _coordinates(address, book)
            except ValueError:
                continue
            original_cell = revisions.original_cell(sheet, row, col)
            template_text = _cell_text(original_cell) if original_cell is not None else None
            try:
                entries = revision_candidates(previous, address, template_text)
            except ValueError:
                continue
            choices = entries or [None]
            slots = []
            for entry in choices:
                placeholder = entry.get("placeholder", "") if entry else ""
                try:
                    sheet, row, col = _coordinates(address, book)
                    (start, end), value, kind = revisions.slot(
                        sheet,
                        row,
                        col,
                        address,
                        placeholder,
                        entry.get("slot_index") if entry else None,
                    )
                except ValueError:
                    continue
                text = _cell_text(sheet._cells.get((row, col)))
                slots.append(
                    {
                        **edit_metadata(value, kind, text[:start], text[end:]),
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


def _revise_cells(book, original, patches, previous, generated):
    expected, planned = {}, defaultdict(list)
    with ExitStack() as resources:
        revisions = _XlsxRevisions(book, _load_template(resources, original), previous, generated)
        for patch in patches:
            sheet, row, col = _coordinates(patch["address"], book)
            address = f"{sheet.title}!{get_column_letter(col)}{row}"
            key = sheet.title, row, col
            try:
                span, _, kind = revisions.slot(
                    sheet, row, col, address, patch.get("placeholder", ""), patch.get("slot_index")
                )
            except ValueError as exc:
                raise ValueError(f"{exc}：{address}") from exc
            patch.update(address=address, data_type=kind or scalar_type(patch["value"]))
            original_cell = revisions.original_cell(sheet, row, col)
            prior = (
                selected_revision(
                    previous,
                    address,
                    patch.get("placeholder", ""),
                    original=_cell_text(original_cell) if original_cell is not None else None,
                    slot_index=patch.get("slot_index"),
                )
                or {}
            )
            if placeholder := prior.get("placeholder"):
                patch["placeholder"] = placeholder
            if prior.get("slot_index") is not None:
                patch["slot_index"] = prior["slot_index"]
            original_cell = revisions.original_cell(sheet, row, col)
            rich_template = (
                original_cell.value
                if prior.get("value") == ""
                and len(revision_entries(previous, address)) == 1
                and original_cell is not None
                and isinstance(original_cell.value, CellRichText)
                else None
            )
            planned[key].append((span, (patch, rich_template)))
        for (sheet, row, col), entries in planned.items():
            cell = book[sheet].cell(row, col)
            for span, (patch, rich_template) in ordered_slots(
                entries, f"{sheet}!{get_column_letter(col)}{row}"
            ):
                expected[sheet, row, col] = _set_value(cell, patch, span, rich_template)
    return expected


def _next_rows(layouts, bounds, appended):
    starts = {}
    for name, (header, _) in layouts.items():
        last = bounds[name][0]
        rows = appended[name]
        if rows and (min(rows) != last + 1 or len(rows) != max(rows) - last):
            raise ValueError(f"追加行须从第 {last + 1} 行开始且连续：{name}")
        following = max(max(rows, default=last), header) + 1
        if following <= EXCEL_ROWS:
            starts[name] = following
    return starts


def _write_cells(book, patches, layouts, template, prior_patches, *, exemplar_mode: bool = False):
    bounds = {}
    protected_ranges = {}
    for sheet in book:
        rows = populated_rows(sheet)
        bounds[sheet.title] = (max(rows, default=0), max(map(max, rows.values()), default=0))
        protected_ranges[sheet.title] = formula_ranges(sheet)
        if sheet.title in layouts:
            header, labels = layouts[sheet.title]
            if rows.get(header) != labels or any(
                region.max_row >= header for region in sheet.merged_cells.ranges
            ):
                raise ValueError(f"追加工作表的表头或合并布局与原模板不一致：{sheet.title}")
    expected = {}
    appended = defaultdict(set)
    previous = defaultdict(list)
    for patch in prior_patches:
        previous[patch["address"]].append(patch)
    positions = defaultdict(list)
    for patch in patches:
        sheet, row, col = _coordinates(patch["address"], book)
        positions[sheet.title, row, col].append(patch)
    for key, entries in sorted(positions.items()):
        sheet_name, row, col = key
        sheet = book[sheet_name]
        address = f"{sheet.title}!{get_column_letter(col)}{row}"
        if _contains(protected_ranges[sheet.title], row, col):
            raise ValueError(f"位置属于公式范围，禁止覆盖：{address}")
        last, width = bounds[sheet.title]
        layout = layouts.get(sheet.title)
        if layout and row <= layout[0]:
            if exemplar_mode:
                raise ValueError(f"位置属于受保护的表头，禁止覆盖：{address}")
        if layout and row > last:
            if col not in layout[1]:
                raise ValueError(f"追加位置超出原有表头：{address}")
            appended[sheet.title].add(row)
        elif (
            (row, col) not in sheet._cells
            and (row > last or col > width)
            and (last, row, col) != (0, 1, 1)
        ):
            raise ValueError(f"不存在的位置：{address}")
        cell = sheet.cell(row, col)
        if _locked(sheet, cell, row, col):
            raise ValueError(f"位置属于受保护的单元格，禁止覆盖：{address}")
        if cell._style is None:
            cell._style = copy(_effective_style(sheet, cell, row, col))
        if isinstance(cell, MergedCell) or cell.data_type == "f":
            raise ValueError(f"位置包含公式或为合并从属单元格，禁止覆盖：{address}")
        if layout and row > last and row > layout[0] + 1 and not cell.has_style:
            cell._style = copy(sheet.cell(row - 1, col)._style)
        text = _cell_text(cell)
        planned = []
        try:
            for patch in entries:
                patch["address"] = address
                original_text = _cell_text(template[sheet_name]._cells.get((row, col)))
                if patch.get("replace_text"):
                    needle = patch["replace_text"]
                    if text.count(needle) != 1:
                        raise ValueError("指定的 replace_text 不存在或不唯一")
                    start = text.index(needle)
                    end = start + len(needle)
                    patch["slot_index"] = 0
                    patch["placeholder"] = needle
                elif (
                    exemplar_mode
                    and not patch.get("placeholder")
                    and patch.get("slot_index") is None
                    and not placeholder_spans(original_text)
                ):
                    start, end = 0, len(text)
                    patch["slot_index"] = 0
                elif (
                    not patch.get("placeholder")
                    and patch.get("slot_index") is None
                    and not placeholder_spans(original_text)
                    and COLON_TAIL_RE.search(original_text)
                ):
                    start = end = len(text)
                    patch["slot_index"] = 0
                else:
                    original_span = slot_span(
                        original_text, patch.get("placeholder", ""), patch.get("slot_index")
                    )
                    (start, end), index = continuation_slot(
                        original_text,
                        text,
                        patch.get("placeholder", ""),
                        patch.get("slot_index"),
                        previous.get(address, []),
                        lambda entry: str(
                            typed_value(entry["value"], entry.get("data_type"), address)
                        ),
                    )
                    patch["slot_index"] = index
                    marker = original_text[slice(*original_span)]
                    if marker.strip():
                        patch["placeholder"] = marker
                planned.append(((start, end), patch))
            for span, patch in ordered_slots(planned, address):
                expected[key] = _set_value(cell, patch, span)
        except ValueError as exc:
            raise ValueError(f"{exc}：{address}") from exc
    return expected, _next_rows(layouts, bounds, appended)


def same_cell_value(cell, value):
    if isinstance(value, (str, CellRichText)) and not str(value):
        return cell.value is None or cell.value == value
    if type(value) is float:
        return type(cell.value) in (int, float) and math.isclose(cell.value, value, rel_tol=1e-12)
    if isinstance(value, (str, CellRichText)):
        return cell.data_type == "s" and cell.value == value
    if isinstance(value, datetime):
        # Excel serializes timestamps with millisecond resolution.
        return (
            isinstance(cell.value, datetime) and abs((cell.value - value).total_seconds()) <= 0.0005
        )
    return type(cell.value) is type(value) and cell.value == value


def _protected_structure(book):
    return {
        sheet.title: (
            frozenset(str(area) for area in sheet.merged_cells.ranges),
            {
                cell.coordinate: (
                    cell.value
                    if isinstance(cell.value, str)
                    else (dict(cell.value), getattr(cell.value, "text", None))
                )
                for cell in sheet._cells.values()
                if cell.data_type == "f"
            },
        )
        for sheet in book
    }


def write_xlsx(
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
    with ExitStack() as resources:
        book = resources.enter_context(closing(load_workbook(source, rich_text=True)))
        initial_images = sum(len(s._images) for s in book.worksheets)
        protected = _protected_structure(book)
        if revisions is None:
            template = book if source == original else _load_template(resources, original)
            layouts = _header_layouts(template)
            added, expected_cells, expected_rows = _batch_patches(book, batches, layouts)
            patches = [*patches, *added]
            expected, next_rows = _write_cells(
                book, patches, layouts, template, prior_patches, exemplar_mode=exemplar_mode
            )
        else:
            expected = _revise_cells(book, original, patches, revisions, generated)
            next_rows = {}
        if images:
            embed_images_in_xlsx(book, list(images))
        book.calculation.fullCalcOnLoad = True
        book.calculation.forceFullCalc = True
        book.save(target)

    verified = load_workbook(target, rich_text=True)
    try:
        if _protected_structure(verified) != protected:
            raise ValueError("Excel 公式或合并区域回读校验失败")
        if images:
            img_total = sum(len(s._images) for s in verified.worksheets)
            if img_total < initial_images + len(images):
                raise ValueError("Excel 图片嵌入回读校验失败")
        for (name, row, col), value in expected.items():
            cell = verified[name].cell(row, col)
            if not same_cell_value(cell, value):
                raise ValueError(f"写入 Excel 后回读失败：{name}!{cell.coordinate}")
    finally:
        verified.close()

    validation = {}
    if batches:
        written_rows = expected_rows & {(sheet, row) for sheet, row, _ in expected}
        if written_rows != expected_rows:
            raise ValueError("写入行与批次计划不一致")
        written_cells = len({patch["address"] for patch in patches} & expected_cells)
        validation = {
            "expected_rows": len(expected_rows),
            "written_rows": len(written_rows),
            "expected_cells": len(expected_cells),
            "written_cells": written_cells,
            "missing_rate": 1 - written_cells / len(expected_cells),
        }
    if next_rows:
        validation["append_start"] = next_rows
    return patches, validation or None
