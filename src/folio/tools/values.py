"""Format-only checks tying numeric values to verified quotes and arithmetic."""

import re
from decimal import Decimal, InvalidOperation, localcontext
from functools import reduce
from operator import mul

from folio.documents.metadata import scalar_type, typed_value
from folio.tools.quantities import normalize_quantity_text, quantities
from folio.tools.units import verify_input_unit, verify_units


def _formula_sources(citation):
    return [cell for cell in citation._xlsx_cells
            if cell.get("cell_type") in {"f", "array_result"} and (
        len(citation._xlsx_cells) == 1 or str(cell.get("raw_value")) in citation.quote
        or citation.quote in str(cell.get("raw_value"))
        or cell.get("display_text") and cell["display_text"] in citation.quote
    )]


def verify_number(value, citations, address):
    expected = Decimal(str(value))
    numbers = set()
    occurrences = []
    for citation in citations:
        if citation._verified_text is None:
            raise ValueError("数值核验前须核验引用地址与原文")
        if _formula_sources(citation):
            raise ValueError("公式及未经重算核验的缓存不能作为结果数值依据，请引用基础数据")
        if citation.value_mode != "raw" and any(
            type(cell.get("raw_value")) in (int, float)
            and cell.get("display_text") != str(cell["raw_value"])
            and (len(citation._xlsx_cells) == 1 or cell.get("display_text") in citation.quote)
            for cell in citation._xlsx_cells
        ):
            raise ValueError(
                "Excel 格式显示值不可直接作为原始数值计算；抄录请用显示文本，"
                "计算请设置引用 value_mode=raw 并引用 raw_value"
            )
        text = normalize_quantity_text(citation._verified_text)
        quote = normalize_quantity_text(citation.quote)
        spans = [(match.start(), match.end()) for match in re.finditer(re.escape(quote), text)]
        for occurrence in quantities(text):
            # A quote such as "25" inside "125" is not evidence for the number 25.
            if any(start <= occurrence.start and occurrence.end <= end for start, end in spans):
                numbers.add(occurrence.value)
                if occurrence.value == expected:
                    occurrences.append(occurrence)
    if not expected.is_finite() or expected not in numbers:
        raise ValueError(f"数值与引用原文不匹配：{address}。请修正抄录值或提供可核验的推导")
    if len(numbers) != 1:
        raise ValueError(
            f"数值引用存在歧义：{address}。请为每个字段提供只包含该数值的精确引用，"
            "表格可使用 cell_sources 按列绑定来源；无法确定时列入待补项"
        )
    return occurrences


def verify_patch(patch, cite):
    kind = patch.data_type or scalar_type(patch.value)
    value = typed_value(patch.value, kind, patch.address)
    if patch.derivation is None:
        for source in patch.sources:
            if any(cell.get("cell_type") != "f" or not isinstance(value, str)
                   or str(cell["raw_value"]) not in value
                   for cell in _formula_sources(source)):
                raise ValueError(
                    "公式缓存尚未核验，不能猜测填写结果；可引用基础数据或复制完整公式文字"
                )
        if kind == "number":
            verify_number(value, patch.sources, patch.address)
        elif isinstance(value, str):
            for source in patch.sources:
                if source.value_mode == "raw":
                    continue
                for cell in source._xlsx_cells:
                    displayed = cell.get("display_text", "")
                    if (
                        cell.get("display_kind") in {"identifier", "percentage"}
                        and displayed
                        and (len(source._xlsx_cells) == 1 or displayed in source.quote)
                        and re.search(
                            r"(?<![\d.])" + re.escape(displayed) + r"(?!\d)", value
                        ) is None
                    ):
                        raise ValueError("抄录须保留 Excel 显示文本中的前导零或百分号")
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
    if not result.is_finite() or Decimal(str(value)) != result:
        raise ValueError(f"数值推导结果不匹配：{patch.address}，无法核验时请列入待补项")
