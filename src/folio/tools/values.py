"""Format-only checks tying numeric values to verified quotes and arithmetic."""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, localcontext
from functools import reduce
from operator import mul

from folio.documents.metadata import scalar_type, typed_value
from folio.tools.quantities import normalize_quantity_text, quantities
from folio.tools.units import verify_input_unit, verify_units

_DERIVATION_TOLERANCE = Decimal("1e-8")
_PURE_QUANTITY_TAIL = re.compile(r"^[\s%‰‱]*([^\W\d][\w%*/^]*)?\s*$", re.UNICODE)


def _cell_matches_quote(cell, quote: str, single_cell: bool) -> bool:
    if single_cell:
        return True
    col = re.sub(r"[0-9]+$", "", str(cell.get("address", "")).rpartition("!")[2])
    displayed = cell.get("display_text") or ""
    raw = "" if cell.get("raw_value") is None else str(cell["raw_value"])
    if col:
        if displayed and f"{col}: {displayed}" in quote:
            return True
        if raw and f"{col}: {raw}" in quote:
            return True
    return bool(
        (displayed and quote == displayed)
        or (raw and quote == raw)
    )


def _formula_sources(citation):
    single = len(citation._xlsx_cells) == 1
    return [
        cell
        for cell in citation._xlsx_cells
        if cell.get("cell_type") in {"f", "array_result"}
        and _cell_matches_quote(cell, citation.quote, single)
    ]


def _display_changes_magnitude(cell) -> bool:
    if cell.get("display_kind") in {"percentage", "identifier"}:
        return True
    displayed = cell.get("display_text", "")
    raw = cell.get("raw_value")
    if displayed == str(raw):
        return False
    found = list(quantities(normalize_quantity_text(displayed)))
    if len(found) != 1:
        return True
    return found[0].value != Decimal(str(raw))


def _cited_quantities(citations):
    numbers = set()
    occurrences = []
    for citation in citations:
        if citation._verified_text is None:
            raise ValueError("数值核验前须核验引用地址与原文")
        text = normalize_quantity_text(citation._verified_text)
        quote = normalize_quantity_text(citation.quote)
        spans = [(match.start(), match.end()) for match in re.finditer(re.escape(quote), text)]
        for occurrence in quantities(text):
            # A quote such as "25" inside "125" is not evidence for the number 25.
            if any(start <= occurrence.start and occurrence.end <= end for start, end in spans):
                numbers.add(occurrence.value)
                occurrences.append(occurrence)
    return numbers, occurrences


def narrow_numeric_sources(value, citations):
    """Narrow row-level multi-citation lists to the citation(s) matching value uniquely."""
    if len(citations) <= 1 or type(value) is bool:
        return citations
    try:
        expected = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return citations
    if not expected.is_finite():
        return citations
    exact = []
    containing = []
    for citation in citations:
        if citation._verified_text is None:
            return citations
        nums, _ = _cited_quantities([citation])
        if expected in nums:
            containing.append(citation)
            if nums == {expected}:
                exact.append(citation)
    if exact and len(exact) == len(containing):
        return exact
    return citations


def verify_number(value, citations, address):
    expected = Decimal(str(value))
    for citation in citations:
        if citation._verified_text is None:
            raise ValueError("数值核验前须核验引用地址与原文")
        if _formula_sources(citation):
            raise ValueError("公式及未经重算核验的缓存不能作为结果数值依据，请引用基础数据")
        single = len(citation._xlsx_cells) == 1
        if citation.value_mode != "raw" and any(
            type(cell.get("raw_value")) in (int, float)
            and _display_changes_magnitude(cell)
            and _cell_matches_quote(cell, citation.quote, single)
            for cell in citation._xlsx_cells
        ):
            raise ValueError(
                "Excel 格式显示值不可直接作为原始数值计算；抄录请用显示文本，"
                "计算请设置引用 value_mode=raw 并引用 raw_value"
            )
    numbers, all_occurrences = _cited_quantities(citations)
    occurrences = [occ for occ in all_occurrences if occ.value == expected]
    if not expected.is_finite() or expected not in numbers:
        raise ValueError(
            f"数值与引用原文不匹配：{address}。"
            "请在 sources 或 cell_sources 中补充包含该数值的逐字引用，或修正抄录值/提供可核验的推导"
        )
    if len(numbers) != 1:
        raise ValueError(
            f"数值引用存在歧义：{address}。请为每个字段提供只包含该数值的精确引用，"
            "表格可使用 cell_sources 按列绑定来源；无法确定时列入待补项"
        )
    return occurrences


def _verify_date(value: datetime, citations, address: str):
    y, m, d = value.year, value.month, value.day
    patterns = (
        rf"(?<!\d){y}[-/.]0?{m}[-/.]0?{d}(?!\d)",
        rf"(?<!\d){y}\s*年\s*0?{m}\s*月\s*0?{d}\s*日",
    )
    for citation in citations:
        quote = normalize_quantity_text(citation.quote)
        if any(re.search(pattern, quote) for pattern in patterns):
            return
    raise ValueError(f"日期与引用原文不匹配：{address}。请修正日期或补充原文依据")


def _verify_string_quantity(value: str, citations, address: str, kind: str):
    if kind not in {"", "text"}:
        return
    normalized = normalize_quantity_text(value).strip()
    if not normalized:
        return
    found = list(quantities(normalized))
    if len(found) != 1:
        return
    qty = found[0]
    prefix = normalized[:qty.start].strip()
    suffix = normalized[qty.end:]
    if prefix or not _PURE_QUANTITY_TAIL.fullmatch(suffix):
        return
    # Bare digit strings (like contact numbers or IDs) are governed by token-boundary checks;
    # enforce numeric quote verification when currency, unit, percent, sign, comma or decimal exist.
    has_numeric_marker = bool(
        qty.currency
        or qty.currency_after
        or suffix.strip()
        or any(ch in normalized for ch in "+-.,")
    )
    if not has_numeric_marker:
        return
    numbers, _ = _cited_quantities(citations)
    if qty.value not in numbers:
        raise ValueError(f"数值与引用原文不匹配：{address}。请修正抄录值或提供可核验的推导")


def verify_patch(patch, cite):
    kind = patch.data_type or scalar_type(patch.value)
    value = typed_value(patch.value, kind, patch.address)
    if patch.derivation is None:
        for source in patch.sources:
            if any(
                cell.get("cell_type") != "f"
                or not isinstance(value, str)
                or str(cell["raw_value"]) not in value
                for cell in _formula_sources(source)
            ):
                raise ValueError(
                    "公式缓存尚未核验，不能猜测填写结果；可引用基础数据或复制完整公式文字"
                )
        if kind == "number":
            verify_number(value, patch.sources, patch.address)
        elif isinstance(value, datetime):
            _verify_date(value, patch.sources, patch.address)
        elif isinstance(value, str):
            for source in patch.sources:
                if source.value_mode == "raw":
                    continue
                single = len(source._xlsx_cells) == 1
                for cell in source._xlsx_cells:
                    displayed = cell.get("display_text", "")
                    if (
                        cell.get("display_kind") in {"identifier", "percentage"}
                        and displayed
                        and _cell_matches_quote(cell, source.quote, single)
                        and re.search(
                            r"(?<![\d.])" + re.escape(displayed) + r"(?!\d)", value
                        ) is None
                    ):
                        raise ValueError("抄录须保留 Excel 显示文本中的前导零或百分号")
            _verify_string_quantity(value, patch.sources, patch.address, patch.data_type)
        return
    if kind != "number":
        raise ValueError("推导仅用于数值字段")
    derivation = patch.derivation
    verify_units(derivation)
    inputs = []
    for entry in derivation.inputs:
        cite(entry.sources)
        occurrences = verify_number(entry.value, entry.sources, patch.address)
        cite(entry.unit_sources)
        verify_input_unit(entry, occurrences)
        inputs.append(Decimal(str(entry.value)))
    with localcontext() as context:
        context.prec = 50
        try:
            match derivation.operation:
                case "sum":
                    result = sum(inputs)
                case "difference":
                    result = inputs[0] - sum(inputs[1:])
                case "product":
                    result = reduce(mul, inputs)
                case "quotient":
                    result = inputs[0] / reduce(mul, inputs[1:])
        except (InvalidOperation, ZeroDivisionError):
            raise ValueError("数值推导无效，请检查输入与除数") from None
    if not result.is_finite() or abs(Decimal(str(value)) - result) > _DERIVATION_TOLERANCE:
        raise ValueError(f"数值推导结果不匹配：{patch.address}，无法核验时请列入待补项")


def filter_idempotent_entries(entries, previous, *, has_other_work: bool):
    """Drop continuation patches identical to an already-written slot value."""
    if not previous or not entries:
        return entries
    prior_map = {}
    prior_by_addr = {}
    for prev in previous:
        addr = prev.get("address", "")
        if not addr:
            continue
        val = str(prev.get("value", "")).strip()
        prior_by_addr.setdefault(addr, []).append(val)
        key = (addr, prev.get("slot_index"), prev.get("placeholder", ""))
        prior_map[key] = val
        prior_map[(addr, prev.get("slot_index"))] = val
        if prev.get("placeholder"):
            prior_map[(addr, prev.get("placeholder"))] = val
        elif prev.get("slot_index") is None:
            prior_map[(addr, None)] = val

    kept = []
    for entry in entries:
        addr = entry.get("address", "")
        val = str(entry.get("value", "")).strip()
        slot_index = entry.get("slot_index")
        placeholder = entry.get("placeholder", "")
        matched = None
        if (addr, slot_index, placeholder) in prior_map:
            matched = prior_map[(addr, slot_index, placeholder)]
        elif slot_index is not None and (addr, slot_index) in prior_map:
            matched = prior_map[(addr, slot_index)]
        elif placeholder and (addr, placeholder) in prior_map:
            matched = prior_map[(addr, placeholder)]
        elif slot_index is None and not placeholder:
            if (addr, None) in prior_map:
                matched = prior_map[(addr, None)]
            elif len(prior_by_addr.get(addr, ())) == 1:
                matched = prior_by_addr[addr][0]
        if matched is not None and matched == val:
            continue
        kept.append(entry)
    if kept or has_other_work:
        return kept
    return entries
