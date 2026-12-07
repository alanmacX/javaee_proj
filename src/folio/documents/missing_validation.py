"""Read the finished document before allowing a missing-item target to be cleared."""

import re
from collections import defaultdict

from docx import Document

from folio.documents.docx_read import target_text, word_targets
from folio.documents.docx_write import docx_editable_cells
from folio.documents.preview_grid import table_grids
from folio.documents.slots import placeholder_spans, writable
from folio.documents.text import line_slots, text_fill_state
from folio.documents.validation import DocumentValidationError
from folio.documents.xlsx_write import xlsx_editable_cells


def _previous_patches(report):
    grouped = defaultdict(list)
    for patch in report.get("patches") or ():
        grouped[patch["address"]].append(patch)
    return {
        address: patches[0] if len(patches) == 1 else {"slots": patches}
        for address, patches in grouped.items()
    }


def _incomplete(target):
    address, marker = target["address"], target.get("placeholder", "")
    raise DocumentValidationError(
        "missing_target_incomplete",
        ["missing_targets", address],
        f"待补项的目标位置仍缺少内容：{address}{' · ' + marker if marker else ''}",
        received=target,
    )


def _validate_text(path, targets, report, original):
    template, current, updates = text_fill_state(path, original, report.get("patches") or [])
    for target in targets:
        match = re.fullmatch(r"line:(\d+)/offset:0(?:/slot:(\d+))?", target["address"])
        if not match or int(match[1]) >= len(template):
            _incomplete(target)
        row = int(match[1])
        marker = target.get("placeholder", "")
        requested_index = target.get("slot_index")
        if match[2] is None and requested_index is None and not marker:
            if line_slots(current[row]) or placeholder_spans(current[row]):
                _incomplete(target)
            continue
        slots = line_slots(template[row])
        if requested_index is not None:
            if match[2] is not None and int(match[2]) != requested_index:
                _incomplete(target)
            slot = requested_index
        elif match[2] is None:
            candidates = [
                index
                for index, (start, end) in enumerate(slots)
                if template[row][start:end] == marker
            ]
            if len(candidates) != 1:
                _incomplete(target)
            slot = candidates[0]
        else:
            slot = int(match[2])
        if slot >= len(slots) or slot not in updates.get(row, {}):
            _incomplete(target)
        start, end = slots[slot]
        if marker and template[row][start:end] != marker:
            _incomplete(target)
        if placeholder_spans(updates[row][slot][2]):
            _incomplete(target)


def validate_missing_targets(path, targets, report, *, original=None):
    targets = [target for entries in targets.values() for target in entries]
    if not targets:
        return
    if path.suffix.lower() in {".txt", ".md"}:
        _validate_text(path, targets, report, original)
        return
    grids = table_grids(path)
    cells = {
        cell["address"]: cell["value"]
        for grid in grids
        for row in grid["rows"]
        for cell in row["cells"]
        if cell["address"] is not None
    }
    if path.suffix.lower() == ".docx":
        cells.update({address: target_text(item) for address, item in word_targets(Document(path))})
    editable_cells = xlsx_editable_cells if path.suffix.lower() == ".xlsx" else docx_editable_cells
    verified = editable_cells(
        path,
        original,
        _previous_patches(report),
        report.get("kind") == "generated_table",
        {target["address"] for target in targets},
    )
    for target in targets:
        address, marker = target["address"], target.get("placeholder", "")
        text = cells.get(address, "")
        slot_index = target.get("slot_index")
        if marker or slot_index is not None:
            metadata = verified.get(address, {})
            choices = metadata.get("edit_slots", [metadata])
            matching = [
                choice
                for choice in choices
                if (
                    choice.get("slot_index") == slot_index
                    if slot_index is not None
                    else choice.get("placeholder") == marker
                )
            ]
            field = matching[0] if len(matching) == 1 else None
            if (
                field is None
                and slot_index is None
                and len(choices) == 1
                and metadata.get("editable")
            ):
                field = metadata
            patches = [
                patch for patch in report.get("patches", []) if patch.get("address") == address
            ]
            matching = [
                patch
                for patch in patches
                if (
                    patch.get("slot_index") == slot_index
                    if slot_index is not None
                    else patch.get("placeholder") == marker
                )
            ]
            if not matching and field and slot_index is not None:
                matching = [
                    patch
                    for patch in patches
                    if patch.get("slot_index") is None
                    and patch.get("placeholder", "") == field.get("placeholder", "")
                ]
            written = matching[0] if len(matching) == 1 else None
            incomplete = (
                field is None
                or written is None
                or field.get("pending")
                or bool(marker and field.get("placeholder") != marker)
                or bool(placeholder_spans(str(written["value"])))
            )
        else:
            incomplete = bool(placeholder_spans(text)) or any(
                patch.get("address") == address and writable(str(patch.get("value", "")))
                for patch in report.get("patches") or ()
            )
        if incomplete:
            _incomplete(target)
