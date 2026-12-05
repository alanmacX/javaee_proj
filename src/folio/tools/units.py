"""Verify explicit unit algebra without guessing aliases or conversion factors."""

import re
import unicodedata

_TERM = re.compile(r"(1|[^\W\d][\w%]*|%)(?:\^([+-]?\d+))?", re.UNICODE)
_ATTACHED_UNIT = re.compile(
    r"[ \t]*((?:[^\W\d][\w%]*|%)(?:\^[+-]?\d+)?"
    r"(?:[ \t]*[*/][ \t]*(?:[^\W\d][\w%]*|1)(?:\^[+-]?\d+)?)*)", re.UNICODE
)


def unit_factors(unit):
    text = unicodedata.normalize("NFKC", unit).strip()
    parts = re.split(r"([*/])", text)
    factors = {}
    sign = 1
    for index, part in enumerate(parts):
        if index % 2:
            sign = 1 if part == "*" else -1
            continue
        match = _TERM.fullmatch(part.strip())
        if match is None and part.strip():
            symbol = part.strip()
            if unicodedata.category(symbol[-1]) == "Sc" and (
                len(symbol) == 1 or symbol[:-1].isascii() and symbol[:-1].isupper()
            ):
                factors[symbol] = factors.get(symbol, 0) + sign
                continue
        if match is None:
            raise ValueError("单位无法核验，请使用明确单位及 *、/、^ 表达；无量纲写 1")
        symbol, exponent = match[1], int(match[2] or 1) * sign
        if abs(exponent) > 100:
            raise ValueError("单位指数超出可核验范围")
        if symbol != "1":
            factors[symbol] = factors.get(symbol, 0) + exponent
    return {symbol: exponent for symbol, exponent in factors.items() if exponent}


def verify_units(derivation):
    inputs = [unit_factors(entry.unit) for entry in derivation.inputs]
    output = unit_factors(derivation.output_unit)
    if derivation.operation in {"sum", "difference"}:
        if any(unit != output for unit in inputs):
            raise ValueError("相加或相减的输入和输出须使用相同单位；未核验的单位换算请列入待补项")
        return
    expected = {}
    for index, unit in enumerate(inputs):
        sign = -1 if derivation.operation == "quotient" and index else 1
        for symbol, exponent in unit.items():
            expected[symbol] = expected.get(symbol, 0) + sign * exponent
    if output != {symbol: exponent for symbol, exponent in expected.items() if exponent}:
        raise ValueError("输出单位与乘除运算不一致；无法核验的单位换算请列入待补项")


def verify_input_unit(entry, occurrences):
    declared = unit_factors(entry.unit)
    attached = []
    for occurrence in occurrences:
        if occurrence.currency:
            attached.append(unit_factors(occurrence.currency))
        if occurrence.currency_after:
            attached.append(unit_factors(occurrence.currency_after))
        if match := _ATTACHED_UNIT.match(occurrence.text, occurrence.end):
            # A prefix currency is already authoritative. Only an additional currency code
            # can contradict it here; ordinary prose following the amount is not its unit.
            if not (occurrence.currency or occurrence.currency_after) or re.fullmatch(
                r"[A-Z]{3}", match[1]
            ):
                attached.append(unit_factors(match[1]))
    if any(unit != declared for unit in attached):
        raise ValueError("输入单位与数值原文相邻的单位不一致；请提供准确单位或列入待补项")
    if not declared:
        return
    if attached:
        return
    # Units in a header or a separate declaration need their own verified citation.
    for source in [*entry.sources, *entry.unit_sources]:
        text = unicodedata.normalize("NFKC", source._verified_text or "")
        quote = unicodedata.normalize("NFKC", source.quote)
        spans = [(match.start(), match.end()) for match in re.finditer(re.escape(quote), text)]
        for token in _ATTACHED_UNIT.finditer(text):
            if unit_factors(token[1]) == declared and any(
                start <= token.start(1) and token.end(1) <= end for start, end in spans
            ):
                return
    raise ValueError("输入单位缺少可核验的原文，请在 sources 或 unit_sources 中提供完整单位引用")
