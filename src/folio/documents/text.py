import re
from collections import defaultdict
from pathlib import Path

from folio.documents.metadata import typed_value
from folio.documents.slots import INLINE_PLACEHOLDER_RE


def read_text(path: Path):
    raw = path.read_bytes()
    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        return raw.decode(encoding), encoding
    except UnicodeDecodeError:
        return raw.decode("gb18030"), "gb18030"


def line_slots(text: str):
    marks = [(match.start(), match.end()) for match in INLINE_PLACEHOLDER_RE.finditer(text)]
    if not marks and (not text.strip() or text.rstrip().endswith((":", "："))):
        start = len(text.rstrip())
        marks.append((start, start))
    return marks


def text_form_structure(path: Path, limit: int = 40):
    text, _ = read_text(path)
    result = []
    for i, line in enumerate(text.splitlines()):
        slots = line_slots(line)
        for j, (start, end) in enumerate(slots):
            address = f"line:{i}/offset:0"
            if len(slots) > 1:
                address += f"/slot:{j}"
            result.append({"address": address, "text": line[:200], "placeholder": line[start:end]})
            if len(result) >= limit:
                return result
    return result


def _text_updates(lines, patches):
    updates = defaultdict(dict)
    for patch in patches:
        address = patch["address"]
        match = re.fullmatch(r"line:(\d+)/offset:0(?:/slot:(\d+))?", address)
        if not match or int(match[1]) >= len(lines):
            raise ValueError(f"不存在的位置：{address}")
        row = int(match[1])
        line = lines[row].rstrip("\r\n")
        locations = line_slots(line)
        slot = int(match[2]) if match[2] is not None else 0
        if slot >= len(locations) or (match[2] is None and len(locations) != 1):
            raise ValueError(f"位置不是可填写的空字段：{address}")
        if slot in updates[row]:
            raise ValueError(f"重复写入位置：{address}")
        typed = typed_value(patch["value"], patch.get("data_type"), address)
        value = str(patch["value"]) if patch.get("data_type") == "date" else str(typed)
        if any(ch in value for ch in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"):
            raise ValueError(f"纯文本字段须为单行：{address}")
        start, end = locations[slot]
        if line[start:end]:
            patch["placeholder"] = line[start:end]
        updates[row][slot] = start, end, value
    return updates


def _render_text(lines, updates):
    lines = list(lines)
    for row, slots in updates.items():
        line = lines[row]
        for start, end, value in sorted(slots.values(), reverse=True):
            line = line[:start] + value + line[end:]
        lines[row] = line
    return "".join(lines)


def write_text_form(source, target, patches, *, original=None, prior_patches=()):
    text, encoding = read_text(source)
    original_text = read_text(original)[0] if original is not None else text
    lines = original_text.splitlines(keepends=True)
    prior = _text_updates(lines, prior_patches)
    if _render_text(lines, prior) != text:
        raise ValueError("续填文件与原待填表格及填写记录不一致，禁止覆盖")
    updates = _text_updates(lines, patches)
    for row, slots in updates.items():
        if prior[row].keys() & slots.keys():
            raise ValueError(f"禁止覆盖已有产物中的已填写位置：line:{row}/offset:0")
        prior[row].update(slots)
    output = _render_text(lines, prior)
    target.write_bytes(output.encode(encoding))
    if target.read_bytes().decode(encoding) != output:
        raise ValueError("纯文本表单写入校验失败")


def text_fill_state(source, original, patches):
    if original is None:
        raise ValueError("缺少原待填表格，无法核验文本待补项目标")
    text, _ = read_text(source)
    template, _ = read_text(original)
    lines = template.splitlines(keepends=True)
    updates = _text_updates(lines, [dict(patch) for patch in patches])
    if _render_text(lines, updates) != text:
        raise ValueError("文件与原待填表格及填写记录不一致，无法确认待补项")
    return template.splitlines(), text.splitlines(), updates


def edit_text(source, target, pairs, append_paragraphs):
    text, encoding = read_text(source)
    eol = match[0] if (match := re.search(r"\r\n|\r|\n", text)) else "\n"
    operations = []
    count = 0
    for old, new in pairs:
        hits = text.count(old)
        if hits:
            count += hits
            text = text.replace(old, new)
            operations.append(f"替换「{old}」→「{new}」（{hits} 处）")
    for extra in append_paragraphs or ():
        if extra.strip():
            addition = re.sub(r"\r\n|\r|\n", eol, extra.strip())
            if text and not text.endswith(eol * 2):
                text += eol if text.endswith(eol) else eol * 2
            text += addition + eol
            operations.append(f"文末追加内容：{extra.strip()[:24]}")
    if not operations:
        raise ValueError("没有找到待替换文本或可追加内容")
    target.write_bytes(text.encode(encoding))
    if target.read_bytes().decode(encoding) != text:
        raise ValueError("纯文本编辑回读校验失败")
    return operations, count
