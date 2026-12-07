"""Inspect actual output bytes for explicit placeholders before delivery."""

from collections import defaultdict
from contextlib import closing
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from folio.documents.docx_read import target_text, word_slot_spans, word_targets
from folio.documents.slots import placeholder_spans
from folio.documents.text import read_text
from folio.documents.xlsx_read import read_xlsx_rows

DELIVERY_SCAN_VERSION = 1
DELIVERY_FORMATS = {".xlsx", ".docx", ".txt", ".md"}
MAX_PLACEHOLDER_DETAILS = 200


def _texts(path):
    suffix = path.suffix.lower()
    if suffix == ".docx":
        for address, target in word_targets(Document(path)):
            yield address, target_text(target)
    elif suffix == ".xlsx":
        with closing(load_workbook(path, read_only=True, data_only=False)) as book:
            for sheet in book:
                rows, _ = read_xlsx_rows(sheet, with_metadata=True)
                for row, cells in rows.items():
                    for col, metadata in cells.items():
                        value = metadata["raw_value"]
                        if isinstance(value, str) and metadata["cell_type"] != "f":
                            yield f"{sheet.title}!{get_column_letter(col)}{row}", value
    elif suffix in {".txt", ".md"}:
        text, _ = read_text(path)
        for row, line in enumerate(text.splitlines()):
            yield f"line:{row}/offset:0", line


def _stable_spans(original, current, patches, spans=None):
    """Map current spans only when the immutable template plus report reproduces the text."""
    spans = placeholder_spans(original) if spans is None else spans
    assigned = {}
    for patch in patches:
        index = patch.get("slot_index")
        if index is None:
            marker = patch.get("placeholder", "")
            matches = [i for i, (a, b) in enumerate(spans) if original[a:b] == marker]
            if len(matches) != 1:
                return {}, set()
            index = matches[0]
        if not isinstance(index, int) or index < 0 or index >= len(spans) or index in assigned:
            return {}, set()
        assigned[index] = str(patch["value"])
    parts, offset, length, ranges = [], 0, 0, {}
    for index, (left, right) in enumerate(spans):
        prefix = original[offset:left]
        value = assigned.get(index, original[left:right])
        parts.extend((prefix, value))
        length += len(prefix)
        ranges[index] = length, length + len(value)
        length += len(value)
        offset = right
    if "".join(parts) + original[offset:] != current:
        return {}, set()
    return ranges, set(assigned)


def inspect_delivery(path: Path, report, *, original=None):
    """Blank cells are not missing fields; only explicit supported placeholder syntax counts."""
    remaining = []
    count = 0
    covered = set()
    originals, geometry = {}, {}
    if original is not None and original.is_file():
        if original.suffix.lower() == ".docx":
            for address, target in word_targets(Document(original)):
                originals[address] = target.text
                paragraphs = [target] if isinstance(target, Paragraph) else target.paragraphs
                offsets, offset = {}, 0
                for paragraph in paragraphs:
                    offsets[paragraph._p] = offset
                    offset += len(paragraph.text) + 1
                geometry[address] = [
                    (offsets[paragraph._p] + left, offsets[paragraph._p] + right)
                    for paragraph, (left, right) in word_slot_spans(target)
                ]
        else:
            originals = dict(_texts(original))
    previous = defaultdict(list)
    for patch in report.get("patches") or ():
        address = patch["address"]
        if path.suffix.lower() in {".txt", ".md"} and "/slot:" in address:
            address, _, index = address.rpartition("/slot:")
            patch = {**patch, "slot_index": int(index)}
        previous[address].append(patch)
    targets = report.get("missing_targets") or {}
    raw_docx_texts = (
        {addr: item.text for addr, item in word_targets(Document(path))}
        if path.suffix.lower() == ".docx"
        else {}
    )
    for address, text in _texts(path):
        if not text.strip():
            continue
        scan_text = raw_docx_texts.get(address, text)
        stable, filled_indices = (
            _stable_spans(originals[address], scan_text, previous[address], geometry.get(address))
            if address in originals else ({}, set())
        )
        for occurrence, (start, end) in enumerate(placeholder_spans(scan_text)):
            marker = scan_text[start:end]
            if not marker.strip():
                continue
            index = next((i for i, (a, b) in stable.items() if a <= start and end <= b), None)
            if index is not None and index in filled_indices:
                continue
            count += 1
            target_address = address
            if (
                path.suffix.lower() in {".txt", ".md"} and index is not None
                and len(stable) > 1
            ):
                target_address = f"{address}/slot:{index}"
            for item, positions in targets.items():
                for position in positions:
                    target = {"address": position} if isinstance(position, str) else position
                    if target.get("address") not in {address, target_address}:
                        continue
                    if target.get("placeholder") and target["placeholder"] != marker:
                        continue
                    if target.get("slot_index") is not None and target["slot_index"] != index:
                        continue
                    covered.add(item)
            if len(remaining) < MAX_PLACEHOLDER_DETAILS:
                remaining.append({
                    "address": target_address, "placeholder": marker, "occurrence": occurrence,
                    "label": f"{target_address} · {marker[:80]}",
                    "text": scan_text[max(0, start - 40):min(end + 40, start + 240)],
                    **({"slot_index": index} if index is not None else {}),
                })
    return {
        "delivery_scan_version": DELIVERY_SCAN_VERSION,
        "remaining_placeholders": remaining,
        "remaining_placeholder_count": count,
        "remaining_placeholders_truncated": count > len(remaining),
        "unresolved_count": count + len(set(report.get("missing") or ()) - covered),
    }
