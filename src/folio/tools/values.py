"""Format-only checks tying numeric values to verified quotes and arithmetic."""

import re
import unicodedata
from decimal import Decimal, InvalidOperation, localcontext
from functools import reduce
from operator import mul

from folio.documents.metadata import scalar_type, typed_value

_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?:[eE][-+]?\d+)?(?![A-Za-z0-9_.])"
)


def verify_number(value, citations, address):
    expected = Decimal(str(value))
    numbers = set()
    for citation in citations:
        if citation._verified_text is None:
            raise ValueError("数值核验前须核验引用地址与原文")
        text = unicodedata.normalize("NFKC", citation._verified_text).replace("−", "-")
        quote = unicodedata.normalize("NFKC", citation.quote).replace("−", "-")
        spans = [(match.start(), match.end()) for match in re.finditer(re.escape(quote), text)]
        for match in _NUMBER.finditer(text):
            # A quote such as "25" inside "125" is not evidence for the number 25.
            if any(start <= match.start() and match.end() <= end for start, end in spans):
                numbers.add(Decimal(match[0].replace(",", "")))
    if not expected.is_finite() or expected not in numbers:
        raise ValueError(f"数值与引用原文不匹配：{address}。请修正抄录值或提供可核验的推导")


def verify_patch(patch, cite):
    kind = patch.data_type or scalar_type(patch.value)
    value = typed_value(patch.value, kind, patch.address)
    if patch.derivation is None:
        if kind == "number":
            verify_number(value, patch.sources, patch.address)
        return
    if kind != "number":
        raise ValueError("推导仅用于数值字段")
    derivation = patch.derivation
    inputs = []
    for entry in derivation.inputs:
        cite(entry.sources)
        verify_number(entry.value, entry.sources, patch.address)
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
