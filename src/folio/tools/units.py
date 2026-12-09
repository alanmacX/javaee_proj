"""Verify explicit unit algebra without guessing aliases or conversion factors."""

import re

from folio.tools.quantities import _ISO_CURRENCIES, _SYMBOL, normalize_quantity_text

_UNIT_ATOM = rf"(?:[A-Z]{{1,3}}[ \t]*{_SYMBOL}|{_SYMBOL}|[^\W\d][\w%]*|%)"
_TERM = re.compile(rf"(1|{_UNIT_ATOM})(?:\^([+-]?\d+))?", re.UNICODE)
_ATTACHED_UNIT = re.compile(
    rf"[ \t]*({_UNIT_ATOM}(?:\^[+-]?\d+)?"
    rf"(?:[ \t]*[*/][ \t]*(?:{_UNIT_ATOM}|1)(?:\^[+-]?\d+)?)*)",
    re.UNICODE,
)
_TRAILING_OP_UNIT = re.compile(
    rf"[ \t]*([*/][ \t]*(?:{_UNIT_ATOM}|1)(?:\^[+-]?\d+)?"
    rf"(?:[ \t]*[*/][ \t]*(?:{_UNIT_ATOM}|1)(?:\^[+-]?\d+)?)*)",
    re.UNICODE,
)
_SUPERSCRIPT_UNIT_RE = re.compile(r"([^\W\d])([¹²³])", re.UNICODE)
_SUPERSCRIPT_DIGITS = {"¹": "^1", "²": "^2", "³": "^3"}


def _normalize_unit_text(text: str) -> str:
    text = normalize_quantity_text(text)
    return _SUPERSCRIPT_UNIT_RE.sub(
        lambda m: f"{m[1]}{_SUPERSCRIPT_DIGITS[m[2]]}", text
    )


def unit_factors(unit):
    text = _normalize_unit_text(unit).strip()
    parts = re.split(r"([*/])", text)
    factors = {}
    sign = 1
    for index, part in enumerate(parts):
        if index % 2:
            sign = 1 if part == "*" else -1
            continue
        item = part.strip()
        match = _TERM.fullmatch(item)
        if match is None:
            raise ValueError("单位无法核验，请使用明确单位及 *、/、^ 表达；无量纲写 1")
        symbol = "".join(match[1].split())
        exponent = int(match[2] or 1) * sign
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
        tail = _normalize_unit_text(occurrence.text[occurrence.end:])
        if occurrence.currency:
            if rate := _TRAILING_OP_UNIT.match(tail):
                attached.append(unit_factors(f"{occurrence.currency}{rate[1]}"))
            else:
                attached.append(unit_factors(occurrence.currency))
        if occurrence.currency_after:
            attached.append(unit_factors(occurrence.currency_after))
        if match := _ATTACHED_UNIT.match(tail):
            token = match[1]
            if occurrence.currency or occurrence.currency_after:
                if token in _ISO_CURRENCIES:
                    attached.append(unit_factors(token))
            elif not declared:
                attached.append(unit_factors(token))
            else:
                parsed = unit_factors(token)
                if parsed == declared:
                    attached.append(parsed)
                elif len(declared) == 1:
                    (symbol, exponent), = declared.items()
                    if exponent == 1 and not symbol.isascii() and token.startswith(symbol):
                        attached.append(declared)
                    else:
                        attached.append(parsed)
                else:
                    attached.append(parsed)
    if any(unit != declared for unit in attached):
        raise ValueError("输入单位与数值原文相邻的单位不一致；请提供准确单位或列入待补项")
    if not declared:
        return
    if attached:
        return
    # Units in a header or a separate declaration need their own verified citation.
    for source in [*entry.sources, *entry.unit_sources]:
        text = _normalize_unit_text(source._verified_text or "")
        quote = _normalize_unit_text(source.quote)
        spans = [(match.start(), match.end()) for match in re.finditer(re.escape(quote), text)]
        for token in _ATTACHED_UNIT.finditer(text):
            if unit_factors(token[1]) == declared and any(
                start <= token.start(1) and token.end(1) <= end for start, end in spans
            ):
                return
    raise ValueError("输入单位缺少可核验的原文，请在 sources 或 unit_sources 中提供完整单位引用")
