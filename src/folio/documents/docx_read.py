from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from folio.documents.slots import placeholder_spans, slot_span, writable

_CLONE_UNSAFE = {qn(f"w:{tag}") for tag in ("tbl", "drawing", "object", "fldSimple", "fldChar")}


def table_cell_address(prefix: str, row: int, column: int) -> str:
    return f"{prefix}/row:{row}/cell:{column}"


def _table_targets(table, prefix):
    seen = set()
    for row_index, row in enumerate(table.rows):
        for col_index, cell in enumerate(row.cells):
            if cell._tc in seen:
                continue
            seen.add(cell._tc)
            address = table_cell_address(prefix, row_index, col_index)
            yield address, cell
            for index, nested in enumerate(cell.tables):
                yield from _table_targets(nested, f"{address}/subtable:{index}")


def word_targets(doc):
    seen_parts = set()
    for index, section in enumerate(doc.sections):
        for kind in (
            "header",
            "footer",
            "first_page_header",
            "first_page_footer",
            "even_page_header",
            "even_page_footer",
        ):
            part = getattr(section, kind)
            if part.is_linked_to_previous or part.part in seen_parts:
                continue
            seen_parts.add(part.part)
            for paragraph_index, paragraph in enumerate(part.paragraphs):
                yield f"{kind}:{index}/paragraph:{paragraph_index}", paragraph
            for table_index, table in enumerate(part.tables):
                yield from _table_targets(table, f"{kind}:{index}/table:{table_index}")
    for index, paragraph in enumerate(doc.paragraphs):
        yield f"paragraph:{index}", paragraph
    for index, table in enumerate(doc.tables):
        yield from _table_targets(table, f"table:{index}")


def target_text(target):
    if isinstance(target, Paragraph):
        return target.text
    return target.text.strip() or target.text


def word_slot_spans(target):
    paragraphs = [target] if isinstance(target, Paragraph) else target.paragraphs
    if all(not paragraph.text.strip() for paragraph in paragraphs):
        paragraphs = paragraphs[:1]
    return [
        (paragraph, span)
        for paragraph in paragraphs
        if paragraph.text.strip() or len(paragraphs) == 1
        for span in placeholder_spans(paragraph.text)
    ]


def docx_slots(path, original=None, patches=()):
    """Expose original, zero-based slot positions independently of surviving placeholder text."""
    targets = dict(word_targets(Document(original or path)))
    written = {}
    for patch in patches:
        written.setdefault(patch["address"], []).append(patch)
    result = []
    for address, target in targets.items():
        slots = word_slot_spans(target)
        filled = set()
        for patch in written.get(address, []):
            if patch.get("slot_index") is not None:
                filled.add(patch["slot_index"])
                continue
            matches = []
            for index, (paragraph, span) in enumerate(slots):
                try:
                    located = slot_span(paragraph.text, patch.get("placeholder", ""))
                except ValueError:
                    continue
                if located == span:
                    matches.append(index)
            if len(matches) == 1:
                filled.add(matches[0])
        result.extend(
            {
                "address": address,
                "slot_index": index,
                "placeholder": paragraph.text[start:end],
                "text": target_text(target)[:300],
                "filled": index in filled,
            }
            for index, (paragraph, (start, end)) in enumerate(slots)
        )
    return result[:1000]


def is_table_header(row):
    markers = row.xpath("./w:trPr/w:tblHeader")
    return bool(markers and markers[0].get(qn("w:val")) not in {"0", "false", "off"})


def read_docx(path, add):
    for address, target in word_targets(Document(path)):
        add(address, target_text(target))


def regular_grid(table):
    rows = list(table.rows)
    matrix = [row.cells for row in rows]
    width = len(table.columns)
    cells = [cell._tc for row in matrix for cell in row]
    if (
        not matrix
        or not width
        or any(len(row) != width for row in matrix)
        or len(set(cells)) != len(cells)
    ):
        return None
    return matrix


def header_labels(row):
    labels = [cell.text for cell in row]
    return (
        labels if len(set(labels)) == len(labels) and all(not writable(x) for x in labels) else []
    )


def writable_row(row):
    return all(writable(cell.text) for cell in row)


def can_clone_row(row):
    return not any(node.tag in _CLONE_UNSAFE for node in row._tr.iter())


def _next_row(table, matrix, original, index, written_addresses):
    for row, cells in enumerate(matrix[1:], 1):
        if writable_row(cells) and not any(
            f"table:{index}/row:{row}/cell:{col}" in written_addresses for col in range(len(cells))
        ):
            return row
    if original is None:
        return None
    original_grid = matrix if original is table else regular_grid(original)
    if original_grid and len(original_grid[0]) == len(matrix[0]):
        if len(original_grid) == 1 and header_labels(original_grid[0]):
            return len(matrix)
        if writable_row(original_grid[-1]) and can_clone_row(original.rows[-1]):
            return len(matrix)
    return None


def _unmerged_header(table):
    for row_idx, row in enumerate(table.rows[:4]):
        cells = row.cells
        if len({cell._tc for cell in cells}) == len(cells):
            labels = header_labels(cells)
            if labels:
                return row_idx, labels
    return None, []


def _next_merged_row(table, header_row, original, index, written_addresses):
    col_count = len(table.rows[header_row].cells)
    for row_idx in range(header_row + 1, len(table.rows)):
        cells = table.rows[row_idx].cells
        if len(cells) != col_count or len({cell._tc for cell in cells}) != len(cells):
            continue
        if writable_row(cells) and not any(
            f"table:{index}/row:{row_idx}/cell:{col}" in written_addresses
            for col in range(col_count)
        ):
            return row_idx
    if original is None or not original.rows:
        return None
    orig_last = original.rows[-1].cells
    curr_last = table.rows[-1].cells
    if (
        len(orig_last) == len(curr_last) == col_count
        and len({cell._tc for cell in orig_last}) == len(orig_last)
        and not is_table_header(original.rows[-1]._tr)
        and writable_row(orig_last)
        and can_clone_row(original.rows[-1])
    ):
        return len(table.rows)
    return None


def docx_structure(path, original=None, written_addresses=frozenset(), *, allow_append=True):
    context = ""
    result = []
    doc = Document(path)
    originals = Document(original).tables if original else []
    for element in doc.iter_inner_content():
        if isinstance(element, Paragraph) and element.text.strip():
            context = element.text
        elif isinstance(element, Table):
            matrix = regular_grid(element)
            if matrix is not None:
                header_row = 0 if header_labels(matrix[0]) else None
                headers = header_labels(matrix[0]) if header_row is not None else []
            else:
                header_row, headers = _unmerged_header(element)
            index = len(result)
            original_table = None
            if allow_append:
                if original is None:
                    original_table = element
                elif index < len(originals):
                    original_table = originals[index]
            if not headers:
                next_row = None
            elif matrix is not None:
                next_row = _next_row(element, matrix, original_table, index, written_addresses)
            else:
                next_row = _next_merged_row(
                    element, header_row, original_table, index, written_addresses
                )
            result.append(
                {
                    "table": index,
                    "context": context[:300],
                    "headers": headers,
                    "header_row": header_row,
                    "next_row": next_row,
                    "row_index_base": 0,
                    "data_rows": max(
                        0, len(element.rows) - (header_row + 1 if header_row is not None else 1)
                    ),
                    "regular_grid": matrix is not None,
                }
            )
            context = ""
    return result
