from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from folio.documents.slots import writable


def _table_targets(table, prefix):
    seen = set()
    for row_index, row in enumerate(table.rows):
        for col_index, cell in enumerate(row.cells):
            if cell._tc in seen:
                continue
            seen.add(cell._tc)
            address = f"{prefix}/row:{row_index}/cell:{col_index}"
            yield address, cell
            for index, nested in enumerate(cell.tables):
                yield from _table_targets(nested, f"{address}/subtable:{index}")


def word_targets(doc):
    seen = set()
    for index, section in enumerate(doc.sections):
        for kind, part in (("header", section.header), ("footer", section.footer)):
            if part.is_linked_to_previous:
                continue
            for paragraph_index, paragraph in enumerate(part.paragraphs):
                value = paragraph.text.strip()
                if value and value not in seen:
                    seen.add(value)
                    yield f"{kind}:{index}/paragraph:{paragraph_index}", paragraph
    for index, paragraph in enumerate(doc.paragraphs):
        yield f"paragraph:{index}", paragraph
    for index, table in enumerate(doc.tables):
        yield from _table_targets(table, f"table:{index}")


def target_text(target):
    if isinstance(target, Paragraph):
        return target.text
    return target.text.strip() or target.text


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


def docx_structure(path):
    context = ""
    result = []
    for element in Document(path).iter_inner_content():
        if isinstance(element, Paragraph) and element.text.strip():
            context = element.text
        elif isinstance(element, Table):
            matrix = regular_grid(element)
            result.append(
                {
                    "table": len(result),
                    "context": context[:300],
                    "headers": header_labels(matrix[0]) if matrix else [],
                    "data_rows": max(0, len(element.rows) - 1),
                    "regular_grid": matrix is not None,
                }
            )
            context = ""
    return result
