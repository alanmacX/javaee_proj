import re
from pathlib import Path

from folio.documents.text import read_text, text_form_structure

_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|[ \t]*)$")
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    cells, current = [], []
    index = 0
    while index < len(stripped):
        char = stripped[index]
        if char == "\\" and index + 1 < len(stripped):
            following = stripped[index + 1]
            if following in "\\|":
                current.append(following)
                index += 2
                continue
        if char == "|":
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    if current or not stripped.endswith("|"):
        cells.append("".join(current).strip())
    return cells


def _is_table_header(lines: list[str], index: int) -> bool:
    if index + 1 >= len(lines):
        return False
    if "|" not in lines[index]:
        return False
    if not _TABLE_SEP.match(lines[index + 1]):
        return False
    return len(_split_table_row(lines[index])) >= 2 and len(_split_table_row(lines[index])) == len(
        _split_table_row(lines[index + 1])
    )


def read_markdown(path: Path, add) -> None:
    """Parse Markdown into headings, GFM pipe tables, fenced code blocks, and text lines."""
    text, _ = read_text(path)
    lines = text.splitlines()
    i = 0
    heading_idx = 0
    table_idx = 0
    code_idx = 0

    while i < len(lines):
        line = lines[i]

        # Fenced code block
        if fence_match := _FENCE.match(line):
            marker = fence_match.group(1)[0]
            min_len = len(fence_match.group(1))
            code_lines = []
            i += 1
            while i < len(lines):
                close = re.match(rf"^\s{{0,3}}{re.escape(marker)}{{{min_len},}}\s*$", lines[i])
                if close:
                    i += 1
                    break
                code_lines.append(lines[i])
                i += 1
            body = "\n".join(code_lines)
            for start in range(0, max(1, len(body)), 2000):
                add(f"code:{code_idx}/offset:{start}", body[start : start + 2000])
            code_idx += 1
            continue

        # GFM pipe table
        if _is_table_header(lines, i):
            header_cells = _split_table_row(lines[i])
            for c, cell in enumerate(header_cells):
                add(f"table:{table_idx}/row:0/cell:{c}", cell)
            i += 2  # skip header + separator
            r = 1
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                row_cells = _split_table_row(lines[i])
                row_cells = (row_cells + [""] * len(header_cells))[: len(header_cells)]
                for c, cell in enumerate(row_cells):
                    add(f"table:{table_idx}/row:{r}/cell:{c}", cell)
                r += 1
                i += 1
            table_idx += 1
            continue

        # ATX heading
        if heading_match := _HEADING.match(line):
            level = len(heading_match.group(1))
            # GFM closing hashes must be preceded by whitespace. C# and C### are content.
            title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", heading_match.group(2) or "").strip()
            add(f"heading:{heading_idx}/level:{level}", title)
            heading_idx += 1
            i += 1
            continue

        # Regular text / list line (preserves line:i/offset:0 address compatibility)
        for start in range(0, max(1, len(line)), 2000):
            add(f"line:{i}/offset:{start}", line[start : start + 2000])
        i += 1


def markdown_structure(path: Path) -> dict:
    """Return parsed Markdown headings, tables, and fillable text slots."""
    blocks: list[dict] = []
    read_markdown(path, lambda address, text: blocks.append({"address": address, "text": text}))

    headings = []
    tables_map: dict[int, dict[int, list[str]]] = {}
    for block in blocks:
        addr = block["address"]
        if addr.startswith("heading:"):
            level = int(addr.split("/level:", 1)[1])
            headings.append({"address": addr, "level": level, "text": block["text"]})
        elif addr.startswith("table:"):
            parts = addr.split("/")
            t_idx = int(parts[0].split(":", 1)[1])
            r_idx = int(parts[1].split(":", 1)[1])
            tables_map.setdefault(t_idx, {}).setdefault(r_idx, []).append(block["text"])

    tables = []
    for t_idx in sorted(tables_map):
        rows = tables_map[t_idx]
        tables.append(
            {
                "table": t_idx,
                "headers": rows.get(0, []),
                "rows": max(0, len(rows) - 1),
            }
        )

    return {
        "headings": headings,
        "tables": tables,
        "text_slots": text_form_structure(path),
    }
