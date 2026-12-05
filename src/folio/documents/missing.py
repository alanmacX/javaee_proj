"""Extract only explicit document addresses from missing-item descriptions."""

import re

from openpyxl.utils.cell import get_column_letter, range_boundaries

from folio.documents.missing_bindings import MissingBindingCatalog
from folio.documents.missing_resolution import (
    current_evidence,
    resolution_history,
    resolution_record,
)
from folio.documents.missing_validation import validate_missing_targets
from folio.documents.preview_grid import table_grids
from folio.documents.slots import PLACEHOLDER_FULL_RE
from folio.documents.validation import DocumentValidationError
from folio.documents.xlsx_read import EXCEL_ADDR_RE, EXCEL_COLUMNS, EXCEL_ROWS

_WORD_ADDRESS = re.compile(
    r"(?<![A-Za-z0-9_:/])(?:(?:first_page_|even_page_)?(?:header|footer):\d+/)?"
    r"(?:paragraph:\d+|table:\d+/row:\d+/cell:\d+"
    r"(?:/subtable:\d+/row:\d+/cell:\d+)*)(?![A-Za-z0-9_/])"
)
_SINGLE_CELL = re.compile(
    r"(?<![\w$])(?P<start>\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})"
    r"(?::(?P<end>\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}))?(?![\w])"
)
_TEXT_ADDRESS = re.compile(r"line:\d+/offset:0(?:/slot:\d+)?")


def _range_targets(name, start, end):
    start = start.replace("$", "").upper()
    if not end:
        return {f"{name}!{start}"}
    region = start + ":" + end.replace("$", "").upper()
    left, top, right, bottom = range_boundaries(region)
    if left > right or top > bottom or (right - left + 1) * (bottom - top + 1) > 10000:
        return {f"{name}!{region}"}
    return {
        f"{name}!{get_column_letter(col)}{row}"
        for row in range(top, bottom + 1)
        for col in range(left, right + 1)
    }


def missing_targets(path, missing, *, grids=None):
    if not missing:
        return {}
    if path.suffix.lower() == ".xlsx":
        grids = table_grids(path) if grids is None else grids
        sheets = "|".join(
            re.escape(name)
            for grid in grids
            for name in (grid["id"], "'" + grid["id"].replace("'", "''") + "'")
        )
        reference = re.compile(
            rf"(?<![A-Za-z0-9_!$])(?P<sheet>{sheets})!\$?(?P<col>[A-Za-z]{{1,3}})"
            r"\$?(?P<row>[1-9][0-9]{0,6})"
            r"(?::(?P<end>\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}))?(?![A-Za-z0-9_])"
        )
        result = {}
        for item in missing:
            candidates = set()
            matches = list(reference.finditer(item))
            for match in matches:
                name = match["sheet"]
                if name.startswith("'"):
                    name = name[1:-1].replace("''", "'")
                coordinate = f"{match['col'].upper()}{match['row']}"
                candidates.update(_range_targets(name, coordinate, match["end"]))
            if not candidates and len(grids) == 1 and "!" not in item:
                for match in _SINGLE_CELL.finditer(item):
                    before, after = item[: match.start()].strip(), item[match.end() :].strip()
                    # A naked course/part code is not an address. Legacy bare coordinates require
                    # an entire address-only item or an explicitly delimited address fragment.
                    marked = (not before and not after) or (
                        before.endswith(("(", "（", "[", "【", "`"))
                        and after.startswith((")", "）", "]", "】", "`"))
                    )
                    if marked:
                        candidates.update(
                            _range_targets(grids[0]["id"], match["start"], match["end"])
                        )
            if any(
                not any(match.start() <= token.start() < match.end() for match in matches)
                for token in re.finditer(r"!\$?[A-Za-z0-9]", item)
            ) or any(item[match.end() :].startswith(":") for match in matches):
                candidates.add(f"地址无法识别：{item}")
            if candidates:
                result[item] = sorted(candidates)
        return result
    pattern = _WORD_ADDRESS if path.suffix.lower() == ".docx" else _TEXT_ADDRESS
    result = {}
    for item in missing:
        matches = list(pattern.finditer(item))
        addresses = {match[0] for match in matches}
        if any(
            not any(match.start() <= token.start() < match.end() for match in matches)
            for token in re.finditer(r"(?:paragraph|table|line):", item)
        ):
            addresses.add(f"地址无法识别：{item}")
        if addresses:
            result[item] = sorted(addresses)
    return result


def normalize_missing_targets(
    path, missing, targets=None, *, grids=None, original=None, check_bindings=False, paths=None
):
    """Normalize target parameters; new bindings additionally inspect immutable template slots."""
    if targets is None:
        targets = {
            item: [{"address": address} for address in addresses]
            for item, addresses in {
                **dict.fromkeys(missing, []),
                **missing_targets(path, missing, grids=grids),
            }.items()
        }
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
    with MissingBindingCatalog(path, original) as catalog:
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
                else:
                    pattern = _WORD_ADDRESS if path.suffix.lower() == ".docx" else _TEXT_ADDRESS
                    if not pattern.fullmatch(address):
                        raise DocumentValidationError(
                            "missing_address_format",
                            [*entry_path, "address"],
                            f"待补项目标地址格式错误：{address}",
                            received=address,
                        )
                marker = entry.get("placeholder")
                marker = "" if marker is None else marker
                if not isinstance(marker, str) or (
                    marker and not PLACEHOLDER_FULL_RE.fullmatch(marker)
                ):
                    position = catalog.slots(address)
                    slots = position[0] if position else []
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
    if not missing:
        return {}, {}
    if path.suffix.lower() == ".xlsx" and grids is None:
        grids = table_grids(path)
    if report.get("missing_targets_version") == 2:
        raw = report.get("missing_targets") or {}
    else:
        # Version 1 targets were inferred from prose, including false positives such as CS101.
        legacy = missing_targets(path, missing, grids=grids)
        raw = {item: [{"address": address} for address in legacy.get(item, [])] for item in missing}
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
        elif item in previous_targets:
            additions = []
        else:
            additions = normalize_missing_targets(
                path, [item], grids=grids, original=original, check_bindings=True, paths=paths
            )[item]
        merged[item] = [*inherited, *(target for target in additions if target not in inherited)]
        if item in previous_unlocated and not additions:
            unlocated[item] = previous_unlocated[item]

    additions = []
    for item in previous_items:
        bound = merged.get(item, previous_targets[item])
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
            # Malformed removals remain rejections. Valid but untrusted items stay visible.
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
