from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt


def span_runs(paragraph, start: int, end: int):
    runs = [
        run
        for item in paragraph.iter_inner_content()
        for run in (item.runs if hasattr(item, "runs") else [item])
    ]
    if start == end and not paragraph.text:
        if not runs:
            return []
        runs = runs[:1]
    allowed = {qn(f"w:{name}") for name in ("rPr", "t", "tab", "br", "cr")}
    offset = 0
    matched = []
    empty_run = None
    for run in runs:
        value = run.text
        stop = offset + len(value)
        if (
            start == end == offset
            and not value
            and empty_run is None
            and all(
                child.tag in allowed
                and (
                    child.tag != qn("w:br")
                    or child.get(qn("w:type")) in (None, "textWrapping")
                )
                for child in run._element
            )
        ):
            empty_run = (run, 0, 0)
        if stop > start and offset < end or (start == end and not matched and stop >= start):
            left, right = max(0, start - offset), max(0, end - offset)
            matched.append((run, left, right))
        offset = stop
    if empty_run is not None:
        matched = [empty_run]
    if not matched:
        raise ValueError("找不到可安全写入的 Word 文本位置")
    if any(
        child.tag not in allowed
        or (child.tag == qn("w:br") and child.get(qn("w:type")) not in (None, "textWrapping"))
        for run, _, _ in matched
        for child in run._element
    ):
        raise ValueError("目标文字与文档对象共用文本运行，无法无损写入")
    return matched


def replace_span(paragraph, start: int, end: int, replacement: str):
    """Change only affected text runs and retain the XML and styling of other runs."""
    matched = span_runs(paragraph, start, end)
    if not matched:
        paragraph.add_run(replacement)
    for run, left, right in matched:
        run.text = run.text[:left] + replacement + run.text[right:]
        replacement = ""


def replace_text(paragraph, old: str, new: str) -> int:
    text = paragraph.text
    spans = []
    start = text.find(old)
    while start >= 0:
        end = start + len(old)
        spans.append((start, end))
        start = text.find(old, end)
    for start, end in reversed(spans):
        replace_span(paragraph, start, end, new)
    return len(spans)


def set_east_asia_font(run, font_name: str):
    """Set both ASCII and East Asian font names so Chinese characters render properly in Word."""
    run.font.name = font_name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for theme_attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rfonts.attrib.pop(qn(theme_attr), None)
    rfonts.set(qn("w:ascii"), font_name)
    rfonts.set(qn("w:hAnsi"), font_name)
    rfonts.set(qn("w:eastAsia"), font_name)


def apply_paragraph_style(
    p,
    *,
    bold: bool | None = None,
    italic: bool | None = None,
    underline: bool | None = None,
    alignment: str | None = None,
    font_name: str | None = None,
    font_size: float | None = None,
    line_spacing: float | None = None,
    first_line_indent_chars: float | None = None,
):
    for run in p.runs:
        if bold is not None:
            run.bold = bold
        if italic is not None:
            run.italic = italic
        if underline is not None:
            run.underline = underline
        if font_name:
            set_east_asia_font(run, font_name)
        if font_size is not None:
            run.font.size = Pt(font_size)
    if alignment is not None:
        options = {
            "left": WD_ALIGN_PARAGRAPH.LEFT,
            "center": WD_ALIGN_PARAGRAPH.CENTER,
            "right": WD_ALIGN_PARAGRAPH.RIGHT,
            "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
        }
        if alignment not in options:
            raise ValueError("alignment 支持 left、center、right、justify")
        p.alignment = options[alignment]
    if line_spacing is not None:
        if not 0.8 <= line_spacing <= 60:
            raise ValueError("line_spacing 超出合理范围")
        p.paragraph_format.line_spacing = (
            Pt(line_spacing) if line_spacing >= 8 else float(line_spacing)
        )
    if first_line_indent_chars is not None:
        if not 0 <= first_line_indent_chars <= 8:
            raise ValueError("first_line_indent_chars 需在 0 到 8 之间")
        base_pt = font_size or (p.runs[0].font.size.pt if p.runs and p.runs[0].font.size else 12.0)
        p.paragraph_format.first_line_indent = (
            Pt(0) if first_line_indent_chars == 0 else Pt(base_pt * first_line_indent_chars)
        )
