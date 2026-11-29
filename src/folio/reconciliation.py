"""Profile source tables and validate data before results are published."""

import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import load_workbook

from folio.documents import _read_xlsx_rows

_DATE = re.compile(r"(?<!\d)(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})(?:日)?(?!\d)")
_DECIMAL = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_UNIT = r"[^\W\d_]{1,12}(?:[/·][^\W\d_]{1,12})?|[%‰°℃$€¥£]"
_QUANTITY = re.compile(rf"({_DECIMAL.pattern})\s*({_UNIT})")
_SCALES = {"千": 1000, "万": 10000, "亿": 100000000}
_EQUALITY = re.compile(
    rf"({_DECIMAL.pattern})\s*({_UNIT})\s*(?:=|等于|兑换|换算为|折合|换)\s*"
    rf"({_DECIMAL.pattern})\s*({_UNIT})"
)
_DAILY = r"新增|日增|每日|当日|单日|本日|daily|new"
_CUMULATIVE = r"累计|累积|cumulative"
_ISSUE_TEXT = re.compile(
    r"(?:模板|表头|工作表).{0,24}(?:无|缺少|没有|未设置).{0,15}列"
    r"|(?:口径|币种).{0,25}(?:冲突|混用|不一致|不同)|汇率(?:说明|采用|按)"
)


class ReconciliationRequired(ValueError):
    def __init__(self, issues):
        self.issues = list(dict.fromkeys(issues))
        super().__init__("；".join(self.issues))


def key(value) -> str:
    return "".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


def as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and (match := _DATE.match(value.strip())):
        try:
            return date(*(int(part) for part in match.groups()))
        except ValueError:
            return None
    return None


def numeric(value) -> Decimal | None:
    if type(value) in (int, float) and math.isfinite(value):
        return Decimal(str(value))
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value).strip()
        if _DECIMAL.fullmatch(text):
            try:
                return Decimal(text.replace(",", ""))
            except InvalidOperation:
                pass
    return None


def split_notes(missing, notices=()):
    data = []
    notes = list(notices or ())
    for item in missing or ():
        (notes if _ISSUE_TEXT.search(item) else data).append(item)
    return list(dict.fromkeys(data)), list(dict.fromkeys(notes))


def _metric_name(header):
    text = re.split(r"[（(]", header, maxsplit=1)[0]
    text = re.sub(rf"^(?:{_CUMULATIVE}|{_DAILY})", "", text, flags=re.I)
    stem = re.sub(r"(?:数量|数|count)$", "", text, flags=re.I)
    if len(key(stem)) >= 2:
        text = stem
    return key(text)


def _unit_label(header):
    match = re.search(r"[（(]\s*([^()（）]{1,20})\s*[)）]$", header)
    return match[1].strip() if match else None


def column_basis(header):
    if re.search(_CUMULATIVE, header, re.I):
        return "cumulative"
    if re.search(_DAILY, header, re.I):
        return "daily"
    return None


def enum_value(value, choices, aliases=()):
    actual = {key(choice): choice for choice in choices}
    if normalized := actual.get(key(value)):
        return normalized
    return actual.get(key(dict(aliases).get(key(value), "")))


@dataclass
class SheetProfile:
    name: str
    headers: dict
    rows: dict
    kinds: dict
    enums: dict
    units: dict
    date_column: int | None
    entity_column: int | None
    dates: dict
    entities: set
    cumulative: dict
    daily_values: dict

    @property
    def columns(self):
        return {key(value): column for column, value in self.headers.items()}

    def summary(self):
        return {
            "sheet": self.name,
            "rows": len(self.rows),
            "fields": [
                {
                    "name": name,
                    "type": self.kinds[column],
                    **({"enum": self.enums[column]} if column in self.enums else {}),
                    **({"unit": self.units[column]} if column in self.units else {}),
                    **(
                        {"cumulative_evidence": self.cumulative[column]}
                        if column in self.cumulative
                        else {}
                    ),
                }
                for column, name in self.headers.items()
            ],
            "date_column": self.headers.get(self.date_column),
            "entity_column": self.headers.get(self.entity_column),
            "distinct_dates": len(self.dates),
            "distinct_entities": len(self.entities),
            "date_range": [str(min(self.dates)), str(max(self.dates))] if self.dates else [],
        }


def _temporal_columns(headers, rows, values, kinds):
    date_fields = [
        col
        for col, field in values.items()
        if len(field) >= 2 and all(as_date(value) for value in field)
    ]
    primary = [col for col in date_fields if re.search(r"日期|date|time|时间", headers[col], re.I)]
    date_col = (primary or date_fields)[0] if len(primary or date_fields) == 1 else None
    if date_col is None:
        return None, None, {}, set(), {}, {}
    dates = Counter(as_date(row.get(date_col)) for row in rows.values())
    dates.pop(None, None)
    entities = []
    for col, field in values.items():
        if col == date_col or kinds[col] != "text" or not field:
            continue
        unique = set(field)
        pairs = {
            (row.get(col), as_date(row.get(date_col)))
            for row in rows.values()
            if row.get(col) is not None and as_date(row.get(date_col))
        }
        # A key repeats over time and almost uniquely identifies records within one date.
        if len(dates) > 1 and len(unique) < len(field) and len(pairs) >= 0.97 * len(field):
            entities.append((len(unique), col, unique))
    if not entities:
        return date_col, None, dates, set(), {}, {}
    _, entity, unique = min(entities, key=lambda item: (item[0], item[1]))
    grouped = defaultdict(list)
    for index, row in rows.items():
        if (day := as_date(row.get(date_col))) and row.get(entity) is not None:
            grouped[row[entity]].append((day, index, row))
    cumulative = {}
    deltas = {}
    for col, name in headers.items():
        if kinds[col] != "number" or re.search(_DAILY, name, re.I):
            continue
        comparisons = increases = decreases = 0
        series = {}
        for group in grouped.values():
            values_by_day = sorted(
                (day, index, value)
                for day, index, row in group
                if (value := numeric(row.get(col))) is not None
            )
            day_counts = Counter(item[0] for item in values_by_day)
            for prev, curr in zip(values_by_day, values_by_day[1:]):
                if prev[0] == curr[0]:
                    continue
                change = curr[2] - prev[2]
                comparisons += 1
                increases += change > 0
                decreases += change < 0
                if (
                    curr[0] - prev[0] == timedelta(days=1)
                    and change >= 0
                    and (day_counts[prev[0]] == day_counts[curr[0]] == 1)
                ):
                    series[curr[1]] = (change, prev[1])
        explicit = bool(re.search(_CUMULATIVE, name, re.I))
        if explicit or (comparisons >= 3 and increases >= 2 and decreases * 20 <= comparisons):
            cumulative[col] = {
                "explicit": explicit,
                "comparisons": comparisons,
                "increases": increases,
                "decreases": decreases,
            }
            deltas[col] = series
    return date_col, entity, dates, unique, cumulative, deltas


def workbook_profiles(path: Path, target_headers=()):
    expected = set(map(key, target_headers))
    book = load_workbook(path, read_only=True, data_only=True)
    result = []
    try:
        for sheet in book:
            raw, _ = _read_xlsx_rows(sheet)
            if not raw:
                continue
            first = min(raw)
            headers = {
                col: str(value)
                for col, value in raw[first].items()
                if isinstance(value, str) and value.strip()
            }
            if len(set(map(key, headers.values()))) != len(headers):
                continue
            overlap = expected & set(map(key, headers.values()))
            if expected and len(overlap) < min(len(expected), max(2, (len(expected) + 1) // 2)):
                continue
            raw.pop(first)
            values = defaultdict(list)
            for row in raw.values():
                for col, value in row.items():
                    if col in headers:
                        values[col].append(value)
            kinds = {}
            enums = {}
            units = {}
            for col, header in headers.items():
                field = values[col]
                if (
                    field
                    and all(numeric(value) is not None for value in field)
                    and any(type(value) in (int, float) for value in field)
                ):
                    kinds[col] = "number"
                elif field and all(as_date(value) for value in field):
                    kinds[col] = "date"
                elif field and all(isinstance(value, str) for value in field):
                    kinds[col] = "text"
                    choices = sorted(set(field))
                    if 1 < len(choices) <= min(32, len(field) // 2):
                        enums[col] = choices
                else:
                    kinds[col] = "unknown"
                if unit := _unit_label(header):
                    units[col] = unit
            date_col, entity, dates, unique, cumulative, deltas = _temporal_columns(
                headers, raw, values, kinds
            )
            enums.pop(entity, None)
            result.append(
                SheetProfile(
                    sheet.title,
                    headers,
                    raw,
                    kinds,
                    enums,
                    units,
                    date_col,
                    entity,
                    dates,
                    unique,
                    cumulative,
                    deltas,
                )
            )
        return result
    finally:
        book.close()


def workbook_header_matches(path: Path, target_headers):
    expected = set(map(key, target_headers))
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        best = 0
        for sheet in book:
            sheet.reset_dimensions()
            headers = next((row for row in sheet.values if any(row)), ())
            best = max(best, len(expected & set(map(key, headers))))
        return best
    finally:
        book.close()


def prose_profile(blocks, headers):
    metrics = {header: _metric_name(header) for header in headers}
    metrics = {header: name for header, name in metrics.items() if len(name) >= 2}
    records = {}
    modes = defaultdict(set)
    units = defaultdict(Counter)
    dates = set()
    fields = Counter()
    for block in blocks:
        text = key(block["text"])
        hits = [text.index(name) for name in metrics.values() if name in text]
        if len(hits) >= 2:
            prefix = text[: min(hits)]
            if prefix and len(prefix) <= 40 and re.fullmatch(r"[\w·.-]+", prefix):
                records[block["address"]] = prefix
                fields.update(header for header, name in metrics.items() if name in text)
                for header, name in metrics.items():
                    for mode, marker in (("daily", _DAILY), ("cumulative", _CUMULATIVE)):
                        if re.search(
                            rf"(?:{marker})[^，,；;。]{{0,28}}{re.escape(name)}"
                            rf"|{re.escape(name)}[^，,；;。]{{0,8}}(?:{marker})",
                            text,
                        ):
                            modes[header].add(mode)
                    if value := quantity_in_record(header, block["text"]):
                        units[header][value[1]] += 1
        for match in _DATE.finditer(block["text"]):
            if day := as_date(match[0]):
                dates.add(day)
    return {
        "record_count": len(records),
        "entity_count": len(set(records.values())),
        "records": records,
        "metrics": {k: sorted(v) for k, v in modes.items()},
        "units": {header: dict(counts) for header, counts in units.items()},
        "dates": sorted(map(str, dates)),
        "fields": dict(fields),
    }


def _column_permission(request, header):
    label = re.escape(key(header))
    text = key(request)
    if not label or re.search(
        r"(?:不要|别|禁止|无需|不得)\s*(?:改变|修改|改动)(?:原)?(?:模板|表头|结构)"
        r"|(?:保留|保持)(?:原|现有)(?:模板结构|表头)|不加任何列",
        text,
    ):
        return False
    denied = (
        r"不要|不必|不用|禁止|别|不得|无需|不(?:需要|新增|增加|添加|追加|加)"
        r"|如果|假如|是否|能否|[?？]"
    )
    allowed = None
    for clause in re.split(r"[。；;，,\n]", request):
        text = key(clause)
        if re.search(denied, text):
            if re.search(label, text):
                allowed = False
            continue
        if re.match(
            rf"^(?:那|你|请|帮我|再|另外)*(?:(?:在|给|为)[^，。;；]{{1,80}}?)?"
            rf"(?:新增|增加|添加|加上|追加|加)(?:一(?:个)?|个)?(?:列|栏|字段)?"
            rf"(?:名为|叫做?)?(?:[「《“'\"]{label}[」》”'\"]|"
            rf"{label}(?:这一?|一)?(?:列|栏|字段)?(?=$|[：:]|再填|并填|然后|来填|后再填))",
            text,
        ):
            allowed = True
    return allowed


def column_authorized(requests, header):
    for request in reversed(requests):
        if (allowed := _column_permission(request, header)) is not None:
            return allowed
    return False


def policy_from_requests(requests):
    result = {"conversions": {}, "basis": None, "snapshot": None, "window": None}
    for request in requests:
        for clause in re.split(r"[。；;\n]", request):
            if re.search(r"不换算|不采用.{0,10}汇率", clause):
                result["conversions"].clear()
            if "不差分" in clause:
                result["basis"] = None
            if re.search(r"不要|不采用|不换算|不差分|不统一|[？?]", clause):
                continue
            for relation in _EQUALITY.finditer(unicodedata.normalize("NFKC", clause)):
                left, right = numeric(relation[1]), numeric(relation[3])
                if left is not None and right is not None and min(left, right) > 0:
                    from_unit, from_scale = unit_parts(relation[2])
                    to_unit, to_scale = unit_parts(relation[4])
                    ratio = right * to_scale / (left * from_scale)
                    if from_unit != to_unit or ratio == 1:
                        result["conversions"][from_unit, to_unit] = ratio
                        result["conversions"][to_unit, from_unit] = 1 / ratio
            if re.search(r"按日差分|统一(?:为|成|按).{0,8}新增|按(?:当日|每日)?新增", clause):
                result["basis"] = "daily"
            elif re.search(r"统一(?:为|成|按).{0,8}累计|(?:只|均)?按累计", clause):
                result["basis"] = "cumulative"
            dates = list(_DATE.finditer(clause))
            if len(dates) == 2 and re.fullmatch(
                r"\s*(?:到|至|[-–—~～]\s*|to)\s*", clause[dates[0].end() : dates[1].start()], re.I
            ):
                start, end = (as_date(item[0]) for item in dates)
                if start and end and start <= end:
                    result["snapshot"] = None
                    result["window"] = (start, end)
            if len(dates) == 1 and (match := dates[0]) and (
                re.search(r"快照|单日|只填|仅填", clause)
                or re.search(r"(?:按|就|选|取|用)\s*$", clause[: match.start()])
                or clause.strip() == match[0]
            ):
                result["snapshot"] = as_date(match[0])
                result["window"] = None
    return result


def unit_parts(unit):
    unit = key(unit)
    scale = _SCALES.get(unit[:1], 1)
    return (unit[1:].lstrip("余") if scale != 1 else unit), scale


def quantity(value):
    if isinstance(value, str) and (match := _QUANTITY.fullmatch(key(value))):
        unit, scale = unit_parts(match[2])
        return numeric(match[1]) * scale, unit
    return None


def quantity_in_record(header: str, text: str):
    name = _metric_name(header)
    if len(name) >= 2 and (
        match := re.search(
            rf"{re.escape(name)}[^0-9，,；;。]{{0,12}}({_QUANTITY.pattern})", key(text), re.I
        )
    ):
        return quantity(match[1])
    return None


def review_merge(profile, sources, headers, policy, requests):
    issues = []
    notes = []
    wanted = set(map(key, headers))
    unit_conflicts = {}
    basis_conflicts = {}
    default_snapshot = None
    day_header = profile.headers.get(profile.date_column)
    if len(profile.dates) > 1 and day_header and key(day_header) not in wanted:
        if policy["snapshot"]:
            notes.append(f"模板无「{day_header}」列，保留 {policy['snapshot']} 单日快照。")
        elif column_authorized(requests, day_header):
            notes.append(f"按指令在生成文件中新增「{day_header}」列。")
        elif not policy["window"]:
            shared = {
                as_date(day) for source in sources.values() for day in source["dates"]
            } & profile.dates.keys()
            default_snapshot = max(shared or profile.dates)
        else:
            issues.append(
                f"模板无「{day_header}」列，请检查能否用现有列区分所选时段的明细。"
            )
    for header in headers:
        col = profile.columns.get(key(header))
        if col is None:
            continue
        units = {
            unit for source in sources.values() for unit in source["units"].get(header, {}) if unit
        }
        reference_unit = profile.units.get(col)
        if units and profile.kinds[col] == "number":
            unit_conflicts[header] = units
            if reference_unit and units != {key(reference_unit)}:
                issues.append(
                    f"「{header}」主表单位为 {reference_unit}，"
                    f"其他来源单位为 {', '.join(sorted(units))}。"
                )
        facts = {mode for source in sources.values() for mode in source["metrics"].get(header, [])}
        if col in profile.cumulative and "daily" in facts:
            basis_conflicts[header] = facts
            main = (
                "标为累计"
                if profile.cumulative[col]["explicit"]
                else "按实体逐日高度单调，疑似累计"
            )
            issues.append(f"「{header}」主表{main}，其他来源标为新增。")
    return {
        "issues": issues,
        "notices": notes,
        "units": unit_conflicts,
        "basis": basis_conflicts,
        "date_header": day_header,
        "default_snapshot": default_snapshot,
    }
