import re
from collections import defaultdict
from copy import deepcopy

from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from folio.documents.docx_read import header_labels, regular_grid, target_text, word_targets
from folio.documents.slots import slot_span, writable
from folio.documents.word_text import replace_span

_TABLE_CELL = re.compile(r"table:(\d+)/row:(\d+)/cell:(\d+)")
_CLONE_UNSAFE = {qn(f"w:{tag}") for tag in ("tbl", "drawing", "object", "fldSimple", "fldChar")}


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
            for column, value in zip(columns, record["values"], strict=True):
                if value is not None:
                    patches.append(
                        {
                            "address": f"table:{index}/row:{row_index}/cell:{column}",
                            "value": value,
                            "sources": record["sources"],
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
        blank_row = all(writable(cell.text) for cell in original_grid[-1])
        header_only = len(original_grid) == 1 and header_labels(original_grid[0])
        if not (blank_row or header_only):
            raise ValueError(f"Word 表格没有可安全扩展的空白行或表头：table:{index}")
        if min(rows) != count or len(rows) != max(rows) - count + 1 or len(rows) > 1000:
            raise ValueError(f"追加行须紧接表格且连续：table:{index}")
        if blank_row:
            prototype = original_table.rows[-1]._tr
            if any(node.tag in _CLONE_UNSAFE for node in prototype.iter()):
                raise ValueError(f"含嵌套表格或文档对象的行不能复制：table:{index}")
            for _ in rows:
                table._tbl.append(deepcopy(prototype))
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


def write_docx(source, target, patches, batches, *, original):
    doc = Document(source)
    template = doc if source == original else Document(original)
    if len(doc.tables) != len(template.tables):
        raise ValueError("续填 Word 产物的表格数量与原模板不一致")
    patches = [*patches, *batch_patches(doc, batches)]
    _expand_tables(doc, template, patches)
    targets = dict(word_targets(doc))
    expected = {}
    for patch in patches:
        address = patch["address"]
        if address in expected:
            raise ValueError(f"重复写入位置：{address}")
        if address not in targets:
            raise ValueError(f"不存在或不可写的位置：{address}")
        item = targets[address]
        try:
            paragraph, (start, end) = _paragraph_slot(item, patch.get("placeholder", ""))
            value = str(patch["value"])
            text = paragraph.text
            replace_span(paragraph, start, end, value)
            if paragraph.text != text[:start] + value + text[end:]:
                raise ValueError("Word 文字写入校验失败")
        except ValueError as exc:
            raise ValueError(f"{exc}：{address}") from exc
        expected[address] = target_text(item)
    doc.save(target)
    written = dict(word_targets(Document(target)))
    for address, text in expected.items():
        if address not in written or target_text(written[address]) != text:
            raise ValueError(f"写入 Word 后回读失败：{address}")
    return patches, None
