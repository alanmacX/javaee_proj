"""Structured missing-item binding and reconciliation for .docx and .xlsx."""

import re
from contextlib import ExitStack, closing

from docx import Document
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter, range_boundaries

from folio.documents.docx_read import word_slot_spans, word_targets
from folio.documents.missing_evidence import (
    citation_key as citation_key,
)
from folio.documents.missing_evidence import (
    current_evidence,
    resolution_history,
    resolution_record,
    validate_missing_targets,
)
from folio.documents.preview_grid import table_grids
from folio.documents.slots import PLACEHOLDER_FULL_RE, placeholder_spans
from folio.documents.validation import DocumentValidationError
from folio.documents.xlsx_read import EXCEL_ADDR_RE, EXCEL_COLUMNS, EXCEL_ROWS

_WORD_ADDRESS = re.compile(
    r"(?<![A-Za-z0-9_:/])(?:(?:first_page_|even_page_)?(?:header|footer):\d+/)?"
    r"(?:paragraph:\d+|table:\d+/row:\d+/cell:\d+"
    r"(?:/subtable:\d+/row:\d+/cell:\d+)*)(?![A-Za-z0-9_/])"
)


def parse_missing_items(items):
    """Parse structured missing_items into (labels, targets, conflicts, parameter_paths)."""
    if items is None:
        return None, None, {}, {}
    labels, mapped, conflicts, paths = [], {}, {}, {}
    for index, item in enumerate(items):
        description = item.get("description", "").strip()
        if not description or description in mapped:
            raise DocumentValidationError(
                "duplicate_missing_item" if description else "empty_missing_item",
                ["missing_items", index, "description"],
                "待补事项描述须非空且互不重复",
                received=description,
                allowed=labels,
            )
        labels.append(description)
        mapped[description] = item.get("targets", [])
        paths[description] = ["missing_items", index, "targets"]
        if item.get("unresolved_conflict") is not None:
            if type(item["unresolved_conflict"]) is not bool:
                raise DocumentValidationError(
                    "missing_conflict_type",
                    ["missing_items", index, "unresolved_conflict"],
                    "unresolved_conflict 须为 true 或 false",
                    received=item["unresolved_conflict"],
                    allowed=[True, False],
                )
            conflicts[description] = item["unresolved_conflict"]
    return labels, mapped, conflicts, paths


def reconcile_notices(prior, notices, *, task_id=None):
    current = list(dict.fromkeys(prior.get("notices") or []))
    history = list(prior.get("notices_history") or [])
    if notices is not None:
        replacement = list(dict.fromkeys(notices))
        for notice in current:
            if notice not in replacement:
                entry = {"notice": notice, **({"task_id": task_id} if task_id else {})}
                if entry not in history:
                    history.append(entry)
        current = replacement
    return {"notices": current, "notices_history": history}


class _BindingCatalog:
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
            else:
                self.loaded[path] = dict(word_targets(Document(path)))
        return self.loaded[path]

    def _position(self, content, address):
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
        else:
            item = content.get(address)
            if item is None:
                return None
            slots = [paragraph.text[start:end] for paragraph, (start, end) in word_slot_spans(item)]
        return [{"slot_index": index, "placeholder": marker} for index, marker in enumerate(slots)]

    def slots(self, address):
        for path in self.paths:
            if (position := self._position(self._load(path), address)) is not None:
                return position
        return None

    def locations(self):
        content = self._load(self.paths[0])
        if self.suffix == ".xlsx":
            return [
                f"{sheet.title}!A1:{get_column_letter(sheet.max_column)}{sheet.max_row}"
                for sheet in content.worksheets[:20]
            ]
        return list(content)[:20]

    def validate(self, target, parameter_path):
        address = target["address"]
        slots = self.slots(address)
        if slots is None:
            raise DocumentValidationError(
                "missing_address_not_found",
                [*parameter_path, "address"],
                f"待补项目标地址不存在：{address}",
                received=address,
                allowed=self.locations(),
                slots=[],
            )
        marker, index = target.get("placeholder", ""), target.get("slot_index")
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


def normalize_missing_targets(
    path, missing, targets=None, *, grids=None, original=None, check_bindings=False, paths=None
):
    targets = targets if targets is not None else dict.fromkeys(missing, [])
    if not isinstance(targets, dict) or set(targets) - set(missing):
        raise DocumentValidationError(
            "missing_key_mismatch",
            ["missing_targets"],
            "待补项目标的名称须属于 missing 列表",
            received=list(targets) if isinstance(targets, dict) else type(targets).__name__,
            allowed=list(missing),
        )
    result = {}
    sheets = None
    if path.suffix.lower() == ".xlsx":
        grids = table_grids(path) if grids is None else grids
        sheets = {grid["id"] for grid in grids}
    with _BindingCatalog(path, original) as catalog:
        for item in missing:
            parameter_path = (paths or {}).get(item, ["missing_targets", item])
            entries = targets.get(item, [])
            if not isinstance(entries, list):
                raise DocumentValidationError(
                    "missing_targets_not_array",
                    parameter_path,
                    "待补项目标须为地址对象列表",
                    received=type(entries).__name__,
                    allowed=["array of {address, placeholder?, slot_index?}"],
                )
            normalized = []
            for entry_index, entry in enumerate(entries):
                entry_path = [*parameter_path, entry_index]
                if not isinstance(entry, dict) or not isinstance(entry.get("address"), str):
                    raise DocumentValidationError(
                        "missing_address_required",
                        [*entry_path, "address"],
                        "待补项目标须包含 address",
                        allowed=["address"],
                    )
                address = entry["address"]
                if sheets is not None:
                    match = EXCEL_ADDR_RE.fullmatch(address)
                    if not match:
                        raise DocumentValidationError(
                            "missing_address_format",
                            [*entry_path, "address"],
                            f"待补项目标地址格式错误：{address}",
                            received=address,
                            allowed=[f"{name}!A1" for name in sorted(sheets)[:20]],
                        )
                    sheet = match["sheet"]
                    if sheet.startswith("'") and sheet.endswith("'"):
                        sheet = sheet[1:-1].replace("''", "'")
                    col, row, _, _ = range_boundaries(f"{match['col']}{match['row']}")
                    if sheet not in sheets or not (
                        1 <= col <= EXCEL_COLUMNS and 1 <= row <= EXCEL_ROWS
                    ):
                        raise DocumentValidationError(
                            "missing_address_not_found",
                            [*entry_path, "address"],
                            f"待补项目标地址不存在：{address}",
                            received=address,
                            allowed=sorted(sheets),
                        )
                    address = f"{sheet}!{get_column_letter(col)}{row}"
                elif not _WORD_ADDRESS.fullmatch(address):
                    raise DocumentValidationError(
                        "missing_address_format",
                        [*entry_path, "address"],
                        f"待补项目标地址格式错误：{address}",
                        received=address,
                    )
                marker = "" if entry.get("placeholder") is None else entry.get("placeholder")
                if not isinstance(marker, str) or (
                    marker and not PLACEHOLDER_FULL_RE.fullmatch(marker)
                ):
                    slots = catalog.slots(address) or []
                    raise DocumentValidationError(
                        "missing_placeholder_format",
                        [*entry_path, "placeholder"],
                        "待补项目标 placeholder 须为支持的占位符；整格目标可省略",
                        received=marker,
                        allowed=[slot["placeholder"] for slot in slots],
                        slots=slots,
                    )
                index = entry.get("slot_index")
                if index is not None and (type(index) is not int or index < 0):
                    raise DocumentValidationError(
                        "missing_slot_index_type",
                        [*entry_path, "slot_index"],
                        "待补项目标 slot_index 须为非负整数",
                        received=index,
                    )
                target = {
                    "address": address,
                    **({"placeholder": marker} if marker else {}),
                    **({"slot_index": index} if index is not None else {}),
                }
                if check_bindings:
                    catalog.validate(target, entry_path)
                if target not in normalized:
                    normalized.append(target)
            result[item] = normalized
    return result


def report_missing_state(path, report, *, grids=None):
    missing = report.get("missing") or []
    if not missing or path.suffix.lower() not in {".xlsx", ".docx"}:
        return {}, {}
    if path.suffix.lower() == ".xlsx" and grids is None:
        grids = table_grids(path)
    raw = report.get("missing_targets") or {}
    targets, unlocated = {}, {}
    for item in missing:
        entries = raw.get(item, [])
        targets[item] = []
        reason = (report.get("missing_unlocated") or {}).get(item)
        if not isinstance(entries, list):
            entries, reason = [], "原待补目标无法定位，请核对后人工确认"
        for entry in entries:
            try:
                valid = normalize_missing_targets(path, [item], {item: [entry]}, grids=grids)[item]
            except ValueError:
                reason = "原待补目标无法定位，请核对后人工确认"
                continue
            targets[item].extend(target for target in valid if target not in targets[item])
        if reason:
            unlocated[item] = reason
    return targets, unlocated


def report_missing_targets(path, report, *, grids=None):
    return report_missing_state(path, report, grids=grids)[0]


def reconcile_missing(
    path,
    report,
    *,
    original=None,
    prior=None,
    missing=None,
    targets=None,
    resolved=(),
    task_id=None,
    written=(),
    selected_documents=(),
    conflicts=None,
    paths=None,
    values_verified=False,
    evidence_contexts=None,
):
    """Close old items only after an authorized write and verification against final file bytes."""
    prior = prior or {}
    previous_items = prior.get("missing") or []
    requested = list(dict.fromkeys(previous_items if missing is None else missing))
    manual = set(resolved)
    if manual - set(previous_items):
        raise DocumentValidationError(
            "missing_item_changed",
            ["resolved_missing"],
            "待补项已变更，请刷新生成文件后重试",
            received=sorted(manual),
            allowed=previous_items,
        )
    requested = [item for item in requested if item not in manual]
    if targets is not None and (not isinstance(targets, dict) or set(targets) - set(requested)):
        raise DocumentValidationError(
            "missing_key_mismatch",
            ["missing_targets"],
            "待补项目标的名称须属于 missing 列表",
            received=list(targets) if isinstance(targets, dict) else type(targets).__name__,
            allowed=requested,
        )
    grids = (
        table_grids(path) if path.suffix.lower() == ".xlsx" and requested + previous_items else None
    )
    previous_targets, previous_unlocated = report_missing_state(path, prior, grids=grids)
    active_conflicts = {**(prior.get("missing_conflicts") or {}), **(conflicts or {})}
    merged, unlocated = {}, {}
    for item in requested:
        inherited = previous_targets.get(item, [])
        if targets is not None and item in targets:
            additions = normalize_missing_targets(
                path,
                [item],
                {item: targets[item]},
                grids=grids,
                original=original,
                check_bindings=True,
                paths=paths,
            )[item]
        else:
            additions = []
        merged[item] = [*inherited, *(target for target in additions if target not in inherited)]
        if item in previous_unlocated and not additions:
            unlocated[item] = previous_unlocated[item]

    additions = []
    for item in previous_items:
        bound = merged.get(item, previous_targets.get(item, []))
        omitted = item not in requested
        if item in manual:
            validate_missing_targets(path, {item: bound}, report, original=original)
            additions.append(resolution_record(item, bound, [], method="manual_confirmation"))
            continue
        if task_id is None:
            if not omitted:
                continue
            if item in previous_unlocated:
                raise DocumentValidationError(
                    "missing_target_unlocated",
                    ["missing", item],
                    "旧待补项目标尚未定位，须保留说明并由用户核对后确认",
                )
            validate_missing_targets(path, {item: bound}, report, original=original)
            additions.append(resolution_record(item, bound, [], method="verified_removal"))
            continue
        proof = None
        if bound and item not in previous_unlocated and not active_conflicts.get(item, False):
            proof = current_evidence(
                bound,
                written,
                task_id,
                selected_documents,
                values_verified=values_verified,
                evidence_contexts=evidence_contexts,
            )
        if proof is not None:
            try:
                validate_missing_targets(path, {item: bound}, report, original=original)
            except ValueError:
                if omitted:
                    raise
            else:
                method = "current_instruction"
                if any(source.get("document_id") != "task_input" for source in proof):
                    method = (
                        "selected_supplement" if selected_documents else "verified_current_source"
                    )
                additions.append(
                    resolution_record(item, bound, proof, task_id=task_id, method=method)
                )
                if item in requested:
                    requested.remove(item)
                merged.pop(item, None)
                unlocated.pop(item, None)
                continue
        if omitted:
            if bound and item not in previous_unlocated:
                validate_missing_targets(path, {item: bound}, report, original=original)
            requested.append(item)
            merged[item] = bound
            if item in previous_unlocated:
                unlocated[item] = previous_unlocated[item]
    return {
        "missing": requested,
        "missing_targets": merged,
        "missing_targets_version": 2,
        "missing_unlocated": unlocated,
        "missing_conflicts": {
            item: True for item in requested if active_conflicts.get(item, False)
        },
        **resolution_history(prior, additions, task_id),
    }
