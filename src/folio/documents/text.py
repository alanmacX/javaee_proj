import re
from pathlib import Path


def read_text(path: Path):
    raw = path.read_bytes()
    encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        return raw.decode(encoding), encoding
    except UnicodeDecodeError:
        return raw.decode("gb18030"), "gb18030"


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
