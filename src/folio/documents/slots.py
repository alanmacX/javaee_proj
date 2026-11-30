import re

PLACEHOLDER_FULL_RE = re.compile(
    r"^\s*(?:"
    r"\{\{[^{}]+\}\}"
    r"|\{[^{}\n]{1,30}\}"
    r"|【\s*(?:待填|请填写|在此填写|必填)[^】]*】"
    r"|（\s*(?:待填|请填写|在此填写|必填)[^）]*）"
    r"|\(\s*(?:待填|请填写|在此填写|必填)[^)]*\)"
    r"|(?P<under>[_＿—\-]{2,})"
    r"|(?:待填写|待填|请填写|在此输入)"
    r")\s*$"
)
INLINE_MUSTACHE_RE = re.compile(r"\{\{[^{}]+\}\}")
INLINE_UNDERLINE_RE = re.compile(r"[_＿]{3,}")


def writable(text: str) -> bool:
    return not text.strip() or PLACEHOLDER_FULL_RE.fullmatch(text) is not None


def slot_span(text: str, placeholder: str = "") -> tuple[int, int]:
    if text.lstrip().startswith("="):
        raise ValueError("位置包含原有公式，禁止覆盖")
    if placeholder:
        matches = [
            match
            for match in re.finditer(re.escape(placeholder), text)
            if PLACEHOLDER_FULL_RE.fullmatch(placeholder)
        ]
    elif writable(text):
        return 0, len(text)
    else:
        matches = [*INLINE_MUSTACHE_RE.finditer(text), *INLINE_UNDERLINE_RE.finditer(text)]
    if len(matches) != 1:
        raise ValueError("位置包含原有内容或占位符不唯一，禁止覆盖")
    return matches[0].span()
