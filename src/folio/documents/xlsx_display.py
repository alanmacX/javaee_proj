"""Conservative Excel display formatting; raw values are always retained separately."""

import math
import re
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

XLSX_METADATA_VERSION = 2
_NUMERIC = re.compile(r"(?P<left>[^0#.,%]*)(?P<whole>0+|#,##0)(?P<places>\.0+)?"
                      r"(?P<percent>%)?(?P<right>[^0#.,%]*)")
_DATE_FORMATS = {
    "yyyy-mm-dd": "%Y-%m-%d", "yyyy/mm/dd": "%Y/%m/%d",
    "mm/dd/yyyy": "%m/%d/%Y", "dd/mm/yyyy": "%d/%m/%Y",
    "mm-dd-yy": "%m-%d-%y", "m/d/yy": "%m/%d/%y",
    "h:mm": "%H:%M", "hh:mm": "%H:%M", "h:mm:ss": "%H:%M:%S",
    "hh:mm:ss": "%H:%M:%S", "yyyy-mm-dd h:mm:ss": "%Y-%m-%d %H:%M:%S",
    "yyyy-mm-dd hh:mm:ss": "%Y-%m-%d %H:%M:%S",
}


def _raw(value):
    if type(value) is float and not math.isfinite(value):
        return str(value)
    if value is None or type(value) in (str, int, float, bool):
        return value
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if getattr(value, "text", None):
        return value.text
    return str(value)


def _format(value, code):
    if value is None or isinstance(value, (str, bool)):
        supported = not isinstance(value, str) or (
            code.count(";") < 3 and ("@" not in code or code == "@")
        )
        return "" if value is None else str(value), "raw", supported
    if type(value) is float and not math.isfinite(value):
        return str(value), "raw", False
    if code in {"General", "@", ""}:
        return str(_raw(value)), "raw", True
    if isinstance(value, (date, datetime, time)):
        if isinstance(value, time) and code.lower() not in {"h:mm", "hh:mm", "h:mm:ss", "hh:mm:ss"}:
            # A time-only Excel serial has no date; strftime would fabricate 1900-01-01.
            return str(_raw(value)), "raw", False
        pattern = _DATE_FORMATS.get(code.lower())
        if pattern:
            if code.lower() == "m/d/yy" and not isinstance(value, time):
                return f"{value.month}/{value.day}/{value.year % 100:02}", "date", True
            if code.lower().startswith("h:") and hasattr(value, "hour"):
                return str(value.hour) + value.strftime(pattern)[2:], "date", True
            if code.lower() == "yyyy-mm-dd h:mm:ss" and isinstance(value, datetime):
                text = value.strftime("%Y-%m-%d ") + str(value.hour) + value.strftime(":%M:%S")
                return text, "date", True
            return value.strftime(pattern), "date", True
        return str(_raw(value)), "raw", False
    if isinstance(value, timedelta) or type(value) not in (int, float):
        return str(_raw(value)), "raw", False
    # Conditions, locale tags, fractions, exponents, padding and fill directives are not guessed.
    if any(char in code for char in "[]_*/?\\"):
        return str(value), "raw", False
    sections = code.split(";")
    if len(sections) > 3 or any(section.count('"') % 2 for section in sections):
        return str(value), "raw", False
    explicit_negative = value < 0 and len(sections) > 1
    if explicit_negative:
        selected = sections[1]
    elif value == 0 and len(sections) > 2:
        selected = sections[2]
    else:
        selected = sections[0]
    # Literal quotes may surround a currency symbol or a fixed label, but not numeric syntax.
    if any(re.search(r"[0#.,%;]", literal) for literal in re.findall(r'"([^"]*)"', selected)):
        return str(value), "raw", False
    selected = selected.replace('"', "")
    match = _NUMERIC.fullmatch(selected)
    if not match:
        return str(value), "raw", False
    places = len(match["places"] or "") - 1
    places = max(places, 0)
    if places > 12 or len(match["whole"]) > 32:
        return str(value), "raw", False
    try:
        with localcontext() as context:
            context.prec = 50
            number = abs(Decimal(str(value))) * (100 if match["percent"] else 1)
            number = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        digits = f"{number:,.{places}f}" if "," in match["whole"] else f"{number:.{places}f}"
        if match["whole"].startswith("00"):
            whole, point, fraction = digits.partition(".")
            digits = whole.zfill(len(match["whole"])) + point + fraction
    except (InvalidOperation, ValueError):
        return str(value), "raw", False
    kind = "percentage" if match["percent"] else (
        "identifier" if match["whole"].startswith("00") and not places else "number"
    )
    prefix = "-" if value < 0 and not explicit_negative else ""
    return prefix + match["left"] + digits + (match["percent"] or "") + match["right"], kind, True


def cell_display(value, number_format="General", data_type="n"):
    raw = _raw(value)
    text, kind, supported = _format(value, number_format) if data_type != "f" else (
        str(raw), "raw", True
    )
    return {
        "raw_value": raw,
        "cell_type": data_type,
        "display_text": text,
        "number_format": number_format,
        "display_kind": kind,
        "format_supported": supported,
        **({"format_notice": "该 Excel 显示格式暂不支持，当前展示原始值"} if not supported else {}),
    }


def searchable_block_text(block):
    cells = block.get("cells") or ([block] if "raw_value" in block else [])
    raw = [str(cell["raw_value"]) for cell in cells if cell.get("raw_value") is not None
           and str(cell["raw_value"]) != cell.get("display_text")]
    return "\n".join([block["text"], *raw])


def formula_cache_metadata(cached):
    """A stored cache is observable evidence of a file value, never proof of recalculation."""
    if cached is None:
        return {
            "cached_raw_value": None,
            "cached_display_text": None,
            "cached_value_status": "unavailable",
            "formula_notice": "公式没有可用的文件缓存；请引用基础数据或将重算结果另存为值",
        }
    failed = cached.get("cell_type") == "e"
    notice = (
        "文件中的公式缓存为错误值，不能作为填写依据"
        if failed else "该值来自文件自带的公式缓存，未经重新计算核验；请引用基础数据或重算结果值"
    )
    if not cached.get("format_supported", True):
        notice += "；缓存显示格式暂不支持，当前展示缓存原始值"
    return {
        "cached_raw_value": cached["raw_value"],
        "cached_display_text": cached["display_text"],
        "cached_value_status": "error" if failed else "available_unverified",
        "formula_notice": notice,
    }
