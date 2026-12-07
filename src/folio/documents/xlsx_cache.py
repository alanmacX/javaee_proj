"""Retain cached values only for formulas whose dependencies are demonstrably unchanged."""

import os
import posixpath
import re
import tempfile
import time
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.cell import range_boundaries

from folio.documents.xlsx_read import EXCEL_COLUMNS, EXCEL_ROWS

_NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_SAFE_FUNCTIONS = {
    "SUM",
    "AVERAGE",
    "COUNT",
    "COUNTA",
    "COUNTBLANK",
    "MIN",
    "MAX",
    "ABS",
    "ROUND",
    "ROUNDUP",
    "ROUNDDOWN",
    "INT",
    "MOD",
    "IF",
    "IFERROR",
    "AND",
    "OR",
    "NOT",
    "TRUE",
    "FALSE",
    "SUMIFS",
    "COUNTIF",
    "COUNTIFS",
    "AVERAGEIFS",
    "LEN",
    "LEFT",
    "RIGHT",
    "MID",
    "CONCATENATE",
    "TRIM",
    "UPPER",
    "LOWER",
}
_CELL_XML = re.compile(
    rb'<c\b(?:[^/>]|/(?!>))*\br="([^"]+)"(?:[^/>]|/(?!>))*(?:/>|>.*?</c>)',
    re.DOTALL,
)
_REFERENCE = re.compile(r"(?:'((?:[^']|'')+)'|([^!]+))!(.+)|(.+)")


def _sheets(archive):
    relations = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    targets = {
        item.attrib["Id"]: posixpath.normpath(
            item.attrib["Target"].lstrip("/")
            if item.attrib["Target"].startswith("/")
            else "xl/" + item.attrib["Target"]
        )
        for item in relations
    }
    book = ET.fromstring(archive.read("xl/workbook.xml"))
    return {
        sheet.attrib["name"]: targets[sheet.attrib[f"{{{_REL}}}id"]]
        for sheet in book.findall("s:sheets/s:sheet", _NS)
    }


def _dependencies(formula, sheet, names, defined_names):
    references = []
    try:
        for token in Tokenizer("=" + formula).items:
            if token.type == "FUNC" and token.subtype == "OPEN":
                if token.value[:-1].upper() not in _SAFE_FUNCTIONS:
                    return None
            if token.type != "OPERAND" or token.subtype != "RANGE":
                continue
            match = _REFERENCE.fullmatch(token.value)
            name = (match[1] or match[2] or sheet).replace("''", "'")
            reference = match[3] or match[4]
            # Defined names can resemble coordinates outside Excel's valid grid (e.g. YTD1).
            # Their definitions may be scoped, dynamic or indirect; do not guess dependencies.
            if reference.casefold() in defined_names:
                return None
            if name not in names or "[" in reference or "]" in reference:
                return None
            bounds = range_boundaries(reference)
            if any(value is None for value in bounds):
                return None
            left, top, right, bottom = bounds
            if not (1 <= left <= right <= EXCEL_COLUMNS and 1 <= top <= bottom <= EXCEL_ROWS):
                return None
            references.append((name, bounds))
    except (ValueError, TypeError, AttributeError, TokenizerError):
        return None
    return references


def preserve_formula_caches(source, target, changed):
    """Unknown functions, named/external references and cyclic dependencies invalidate caches."""
    with ZipFile(source) as archive:
        source_sheets = _sheets(archive)
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        defined_names = {
            entry.attrib["name"].casefold()
            for entry in workbook.findall("s:definedNames/s:definedName", _NS)
        }
        formulas, opaque_regions = {}, defaultdict(list)
        for sheet, member in source_sheets.items():
            root = ET.fromstring(archive.read(member))
            for cell in root.findall(".//s:sheetData/s:row/s:c", _NS):
                formula = cell.find("s:f", _NS)
                if formula is None:
                    continue
                if region := formula.get("ref"):
                    # Array/data-table followers are calculated cells even without their own <f>.
                    # Treat the entire region as opaque rather than trusting follower scalars.
                    opaque_regions[sheet].append(range_boundaries(region))
                value = cell.find("s:v", _NS)
                formulas[sheet, cell.attrib["r"]] = (
                    formula.text or "",
                    dict(formula.attrib),
                    None if value is None else value.text,
                    cell.attrib.get("t", "n"),
                )
    formula_positions, changed_positions = defaultdict(list), defaultdict(list)
    for key in formulas:
        col, row, _, _ = range_boundaries(key[1])
        formula_positions[key[0]].append((row, col, key))
    for sheet, row, col in changed:
        changed_positions[sheet].append((row, col, None))
    for positions in (formula_positions, changed_positions):
        for entries in positions.values():
            entries.sort(key=lambda item: item[:2])

    def in_range(positions, name, bounds):
        left, top, right, bottom = bounds
        entries = positions.get(name, [])
        first = bisect_left(entries, top, key=lambda item: item[0])
        last = bisect_right(entries, bottom, key=lambda item: item[0])
        return (key for _, col, key in entries[first:last] if left <= col <= right)

    def opaque_dependency(name, bounds):
        left, top, right, bottom = bounds
        return any(
            region_left <= right
            and left <= region_right
            and region_top <= bottom
            and top <= region_bottom
            for region_left, region_top, region_right, region_bottom in opaque_regions.get(name, ())
        )

    dependencies, dependents = {}, defaultdict(set)
    for key, (formula, attributes, value, kind) in formulas.items():
        # A cacheless or opaque formula can never contribute a trusted cached value.
        if value is None or attributes or kind not in {"n", "b", "e", "str"}:
            continue
        references = _dependencies(formula, key[0], source_sheets, defined_names)
        if references is None or any(
            opaque_dependency(name, bounds)
            or any(True for _ in in_range(changed_positions, name, bounds))
            for name, bounds in references
        ):
            continue
        inputs = set()
        for name, bounds in references:
            inputs.update(in_range(formula_positions, name, bounds))
        dependencies[key] = inputs
        for dependency in inputs:
            dependents[dependency].add(key)
    # Iterative topological traversal also excludes cycles and dependencies with no trusted cache.
    ready = deque(key for key, inputs in dependencies.items() if not inputs)
    caches = {}
    while ready:
        key = ready.popleft()
        caches[key] = formulas[key]
        for dependent in dependents[key]:
            dependencies[dependent].discard(key)
            if not dependencies[dependent]:
                ready.append(dependent)
    if not caches and not opaque_regions:
        return
    target_path = Path(target)
    with ZipFile(target_path) as archive:
        target_sheets = {member: name for name, member in _sheets(archive).items()}
        members = [(info, archive.read(info.filename)) for info in archive.infolist()]
    fd, temp_name = tempfile.mkstemp(
        dir=target_path.parent, prefix=".xlsx-cache-", suffix=".tmp"
    )
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with ZipFile(temp_path, "w") as archive:
            for info, data in members:
                if info.filename in target_sheets:
                    sheet = target_sheets[info.filename]

                    def restore(match):
                        raw = match[0]
                        if raw.endswith(b"/>"):
                            return raw
                        key = sheet, match[1].decode("utf-8")
                        col, row, _, _ = range_boundaries(key[1])
                        if opaque_dependency(sheet, (col, row, col, row)):
                            xml = re.sub(
                                rb"<v(?:\s[^>]*)?>.*?</v>|<v\s*/>|<is(?:\s[^>]*)?>.*?</is>",
                                b"",
                                raw,
                                flags=re.S,
                            )
                            start, rest = xml.split(b">", 1)
                            start = re.sub(rb'\s+t="(?:inlineStr|s)"', b"", start)
                            return start + b">" + rest
                        if key not in caches:
                            return raw
                        cell = ET.fromstring(raw)
                        formula = cell.find("f")
                        old_formula, _, value, kind = caches[key]
                        if formula is None or formula.attrib or formula.text != old_formula:
                            return raw
                        xml = re.sub(rb"<v(?:\s[^>]*)?>.*?</v>|<v\s*/>", b"", raw, flags=re.S)
                        if kind != "n":
                            start, rest = xml.split(b">", 1)
                            start = re.sub(rb'\s+t="[^"]*"', b"", start)
                            xml = start + f' t="{kind}">'.encode() + rest
                        return xml[:-4] + f"<v>{escape(value)}</v></c>".encode("utf-8")

                    data = _CELL_XML.sub(restore, data)
                archive.writestr(info, data)
        for attempt in range(8):
            try:
                temp_path.replace(target_path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        temp_path.unlink(missing_ok=True)
