"""Lexical quantities retain currency, sign and their original evidence span."""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

# Closed ISO 4217 currency code set (+ RMB) — international format standard, not business semantics.
_ISO_CURRENCIES = frozenset({
    "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
    "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BRL",
    "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHF", "CLP", "CNH",
    "CNY", "COP", "CRC", "CUP", "CVE", "CZK", "DJF", "DKK", "DOP", "DZD",
    "EGP", "ERN", "ETB", "EUR", "FJD", "FKP", "GBP", "GEL", "GHS", "GIP",
    "GMD", "GNF", "GTQ", "GYD", "HKD", "HNL", "HRK", "HTG", "HUF", "IDR",
    "ILS", "INR", "IQD", "IRR", "ISK", "JMD", "JOD", "JPY", "KES", "KGS",
    "KHR", "KMF", "KPW", "KRW", "KWD", "KYD", "KZT", "LAK", "LBP", "LKR",
    "LRD", "LSL", "LYD", "MAD", "MDL", "MGA", "MKD", "MMK", "MNT", "MOP",
    "MRU", "MUR", "MVR", "MWK", "MXN", "MYR", "MZN", "NAD", "NGN", "NIO",
    "NOK", "NPR", "NZD", "OMR", "PAB", "PEN", "PGK", "PHP", "PKR", "PLN",
    "PYG", "QAR", "RMB", "RON", "RSD", "RUB", "RWF", "SAR", "SBD", "SCR",
    "SDG", "SEK", "SGD", "SHP", "SLE", "SOS", "SRD", "SSP", "STN", "SYP",
    "SZL", "THB", "TJS", "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS",
    "UAH", "UGX", "USD", "UYU", "UZS", "VES", "VND", "VUV", "WST", "XAF",
    "XCD", "XOF", "XPF", "YER", "ZAR", "ZMW", "ZWL",
})
_ISO_PATTERN = "|".join(sorted(_ISO_CURRENCIES))

# Unicode's currency-symbol category is a format rule, not a currency conversion table.
_SYMBOL = "[" + re.escape("".join(
    chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) == "Sc"
)) + "]"
_CURRENCY = rf"(?:[A-Z]{{1,3}}[ \t]*{_SYMBOL}|(?:{_ISO_PATTERN})|{_SYMBOL})"
_SUFFIX_CURRENCY = re.compile(
    rf"[ \t]*(?P<currency>{_CURRENCY})(?![A-Za-z0-9_]|[ \t]*[*/^])"
)
_ACCOUNT_PREFIX = re.compile(rf"(?<![A-Za-z0-9_])(?P<currency>{_CURRENCY})[ \t]*\([ \t]*$")
_UNCONSUMED_CURRENCY = re.compile(rf"(?<![A-Za-z0-9_]){_CURRENCY}[ \t]*$")
_SUPERSCRIPT_OR_FRACTION = r"\u00B2\u00B3\u00B9\u2070-\u2079\u00BC-\u00BE\u2150-\u215E"
_QUANTITY = re.compile(
    rf"(?<![A-Za-z0-9_.+\-^{_SUPERSCRIPT_OR_FRACTION}])(?<!\d,)"
    r"(?:(?P<before>[+-])[ \t]*)?"
    rf"(?:(?P<currency>{_CURRENCY})[ \t]*)?"
    r"(?:(?P<after>[+-])[ \t]*)?"
    r"(?P<number>(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
    rf"(?:[eE][-+]?\d+)?)(?!\d|[.,]\d|[eE][-+]?\d"
    rf"|-\d{{1,2}}-\d{{1,2}}(?!\d)|/\d{{1,2}}/\d{{1,2}}(?!\d)|[{_SUPERSCRIPT_OR_FRACTION}])"
)
_WIDTH_MAP = str.maketrans(
    {
        **{code: chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F) if code != 0xFF0C},
        0x3000: " ",
        0x00A0: " ",
        0xFFE5: "¥",
        0xFFE1: "£",
        0x2212: "-",
        0x2013: "-",
    }
)


@dataclass(frozen=True)
class Quantity:
    text: str
    start: int
    end: int
    value: Decimal
    currency: str | None
    currency_after: str | None


def normalize_quantity_text(text):
    # Targeted width/sign normalization avoids NFKC turning superscripts/fractions into digits.
    return text.translate(_WIDTH_MAP)


def _valid_currency(value):
    return value in _ISO_CURRENCIES or (
        unicodedata.category(value[-1]) == "Sc"
        and (len(value) == 1 or value[:-1].isascii() and value[:-1].isupper())
    )


def quantities(text):
    for match in _QUANTITY.finditer(text):
        currency = match["currency"]
        if currency:
            currency = "".join(currency.split())
        if currency and not _valid_currency(currency):
            continue
        # Two explicit signs do not define a safe amount to copy.
        if match["before"] and match["after"]:
            continue
        value = Decimal(match["number"].replace(",", ""))
        if (match["before"] or match["after"]) == "-":
            value = -value
        start, end = match.start(), match.end()
        currency_after = None
        if suffix := _SUFFIX_CURRENCY.match(text, end):
            currency_after = "".join(suffix["currency"].split())
            end = suffix.end()
        if currency and currency_after and currency != currency_after:
            continue
        before = text[:start]
        if currency is None and currency_after is None and (
            prefix := _ACCOUNT_PREFIX.search(before)
        ):
            currency = "".join(prefix["currency"].split())
            if not _valid_currency(currency):
                continue
            start = prefix.start()
            before = text[:start] + "("
        unary_minus = re.search(r"-[ \t]*\([ \t]*$", before)
        opening = re.search(r"\([ \t]*$", before)
        closing = re.match(r"[ \t]*\)", text[end:])
        if unary_minus and closing and not (match["before"] or match["after"]):
            start = min(start, unary_minus.start())
            end, value = end + closing.end(), -value
        elif (currency or currency_after) and opening:
            if closing is None:
                continue
            if match["before"] or match["after"]:
                continue
            start = min(start, opening.start())
            end, value = end + closing.end(), -value
        elif opening and not (match["before"] or match["after"]):
            pre_open = text[:opening.start()].rstrip()
            closing_unit = (
                closing
                or re.match(r"[ \t]*[^\W\d\s)]+[ \t]*\)", text[end:])
            )
            is_accounting_context = (
                closing_unit is not None
                and (not pre_open or pre_open[-1] in ":：;；,，\t(")
                and (
                    "," in match["number"]
                    or closing_unit is not closing
                    or not pre_open
                    or pre_open[-1] in ":：;；,，"
                )
            )
            if is_accounting_context:
                start = min(start, opening.start())
                end, value = end + closing_unit.end(), -value
        prefix = text[:start].rstrip()
        if prefix and (prefix[-1] in "+-" or unicodedata.category(prefix[-1]) == "Sc"):
            continue
        if _UNCONSUMED_CURRENCY.search(prefix):
            continue  # Do not fall back to a bare magnitude inside an unsupported amount.
        yield Quantity(text, start, end, value, currency, currency_after)
