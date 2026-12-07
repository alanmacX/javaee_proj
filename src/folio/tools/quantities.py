"""Lexical quantities retain currency, sign and their original evidence span."""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

# Unicode's currency-symbol category is a format rule, not a currency conversion table.
_SYMBOL = "[" + re.escape("".join(
    chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) == "Sc"
)) + "]"
_CURRENCY = rf"(?:[A-Z]{{1,3}}[ \t]*{_SYMBOL}|[A-Z]{{3}}|{_SYMBOL})"
_SUFFIX_CURRENCY = re.compile(rf"[ \t]*(?P<currency>{_CURRENCY})(?![A-Za-z0-9_])")
_ACCOUNT_PREFIX = re.compile(rf"(?<![A-Za-z0-9_])(?P<currency>{_CURRENCY})[ \t]*\([ \t]*$")
_UNCONSUMED_CURRENCY = re.compile(rf"(?<![A-Za-z0-9_]){_CURRENCY}[ \t]*$")
_QUANTITY = re.compile(
    r"(?<![A-Za-z0-9_.,+\-^])"
    r"(?:(?P<before>[+-])[ \t]*)?"
    rf"(?:(?P<currency>{_CURRENCY})[ \t]*)?"
    r"(?:(?P<after>[+-])[ \t]*)?"
    r"(?P<number>(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
    r"(?:[eE][-+]?\d+)?)(?!\d|[.,]\d|[eE][-+]?\d)"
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
    return unicodedata.normalize("NFKC", text).replace("−", "-")


def _valid_currency(value):
    return (len(value) == 3 and value.isascii() and value.isalpha() and value.isupper()) or (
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
        opening = re.search(r"\([ \t]*$", before)
        closing = re.match(r"[ \t]*\)", text[end:])
        if (currency or currency_after) and opening:
            if closing is None:
                continue
            if match["before"] or match["after"]:
                continue
            start = min(start, opening.start())
            end, value = end + closing.end(), -value
        prefix = text[:start].rstrip()
        if prefix and (prefix[-1] in "+-" or unicodedata.category(prefix[-1]) == "Sc"):
            continue
        if _UNCONSUMED_CURRENCY.search(prefix):
            continue  # Do not fall back to a bare magnitude inside an unsupported amount.
        yield Quantity(text, start, end, value, currency, currency_after)
