"""Inspect real template positions when binding a newly declared missing item."""

import re
from contextlib import ExitStack, closing

from docx import Document
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter

from folio.documents.docx_read import word_slot_spans, word_targets
from folio.documents.slots import placeholder_spans
from folio.documents.text import line_slots, read_text
from folio.documents.validation import DocumentValidationError


class MissingBindingCatalog:
    def __init__(self, path, original=None):
        self.paths = list(dict.fromkeys(p for p in (original, path) if p is not None))
        self.suffix = path.suffix.lower()
        self.resources = ExitStack()
        self.loaded = {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return self.resources.__exit__(*args)

    def _load(self, path):
        if path not in self.loaded:
            if self.suffix == ".xlsx":
                self.loaded[path] = self.resources.enter_context(closing(load_workbook(path)))
            elif self.suffix == ".docx":
                self.loaded[path] = dict(word_targets(Document(path)))
            else:
                self.loaded[path] = read_text(path)[0].splitlines()
        return self.loaded[path]

    def _position(self, content, address):
        address_slot = None
        if self.suffix == ".xlsx":
            name, _, coordinate = address.rpartition("!")
            if name not in content.sheetnames:
                return None
            row, col = coordinate_to_tuple(coordinate)
            sheet = content[name]
            if row > sheet.max_row or col > sheet.max_column:
                return None
            cell = sheet._cells.get((row, col))
            if isinstance(cell, MergedCell):
                return None
            text = "" if cell is None or cell.value is None else str(cell.value)
            slots = [text[start:end] for start, end in placeholder_spans(text)]
        elif self.suffix == ".docx":
            item = content.get(address)
            if item is None:
                return None
            slots = [paragraph.text[start:end] for paragraph, (start, end) in word_slot_spans(item)]
        else:
            match = re.fullmatch(r"line:(\d+)/offset:0(?:/slot:(\d+))?", address)
            if match is None or int(match[1]) >= len(content):
                return None
            text = content[int(match[1])]
            slots = [text[start:end] for start, end in line_slots(text)]
            address_slot = int(match[2]) if match[2] is not None else None
            if address_slot is not None and address_slot >= len(slots):
                return None
        return [
            {"slot_index": index, "placeholder": marker} for index, marker in enumerate(slots)
        ], address_slot

    def slots(self, address):
        for path in self.paths:
            if position := self._position(self._load(path), address):
                return position
        return None

    def locations(self):
        content = self._load(self.paths[0])
        if self.suffix == ".xlsx":
            return [
                f"{sheet.title}!A1:{get_column_letter(sheet.max_column)}{sheet.max_row}"
                for sheet in content.worksheets[:20]
            ]
        if self.suffix == ".docx":
            return list(content)[:20]
        return [f"line:{row}/offset:0" for row in range(min(20, len(content)))]

    def validate(self, target, parameter_path):
        address = target["address"]
        position = self.slots(address)
        if position is None:
            raise DocumentValidationError(
                "missing_address_not_found",
                [*parameter_path, "address"],
                f"待补项目标地址不存在：{address}",
                received=address,
                allowed=self.locations(),
                slots=[],
            )
        slots, address_slot = position
        marker, index = target.get("placeholder", ""), target.get("slot_index")
        if address_slot is not None:
            if index is not None and index != address_slot:
                raise DocumentValidationError(
                    "missing_slot_mismatch",
                    [*parameter_path, "slot_index"],
                    "slot_index 与文本地址中的原空位索引不一致",
                    received=index,
                    allowed=[address_slot],
                    slots=slots,
                )
            index = address_slot
        if index is not None:
            candidates = [slot for slot in slots if slot["slot_index"] == index]
            if not candidates:
                raise DocumentValidationError(
                    "missing_slot_out_of_range",
                    [*parameter_path, "slot_index"],
                    "slot_index 超出原位置的空位范围",
                    received=index,
                    allowed=[slot["slot_index"] for slot in slots],
                    slots=slots,
                )
            if marker and candidates[0]["placeholder"] != marker:
                raise DocumentValidationError(
                    "missing_placeholder_mismatch",
                    [*parameter_path, "placeholder"],
                    "placeholder 与 slot_index 指定的原空位不一致",
                    received=marker,
                    allowed=[candidates[0]["placeholder"]],
                    slots=slots,
                )
        elif marker and len([slot for slot in slots if slot["placeholder"] == marker]) != 1:
            raise DocumentValidationError(
                "missing_placeholder_not_unique",
                [*parameter_path, "placeholder"],
                "placeholder 在原位置不存在或不唯一；请使用真实标记及原 slot_index",
                received=marker,
                allowed=[slot["placeholder"] for slot in slots],
                slots=slots,
            )
