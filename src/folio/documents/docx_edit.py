from collections import Counter

from docx import Document
from docx.text.paragraph import Paragraph

from folio.documents.docx_read import target_text, word_targets
from folio.documents.word_text import apply_paragraph_style, replace_text

_REGIONS = {
    "paragraph": "正文",
    "table": "表格",
    "header": "页眉",
    "footer": "页脚",
    "first_page_header": "首页页眉",
    "first_page_footer": "首页页脚",
    "even_page_header": "偶数页页眉",
    "even_page_footer": "偶数页页脚",
}


def edit_docx(
    source,
    output,
    pairs,
    *,
    paragraph=None,
    paragraph_end=None,
    replace_addresses=None,
    scope=None,
    bold=None,
    italic=None,
    underline=None,
    alignment=None,
    font_name=None,
    font_size=None,
    line_spacing=None,
    first_line_indent_chars=None,
    append_paragraphs=None,
    insert_after_paragraph=None,
    insert_text="",
):
    operations = []
    count = 0
    book = Document(source)
    # All indices and scopes refer to the input document, even after inserting paragraphs.
    input_paragraphs = list(book.paragraphs)
    has_style = any(
        option is not None
        for option in (
            bold,
            italic,
            underline,
            alignment,
            font_name,
            font_size,
            line_spacing,
            first_line_indent_chars,
        )
    )
    if paragraph is not None:
        end = paragraph if paragraph_end is None else paragraph_end
        if not (0 <= paragraph <= end < len(book.paragraphs)):
            raise ValueError("段落索引超出范围")
        if pairs and replace_addresses is None and not has_style:
            replace_addresses = [f"paragraph:{i}" for i in range(paragraph, end + 1)]
    locations = dict(word_targets(book))
    if replace_addresses is not None:
        if not replace_addresses or set(replace_addresses) - locations.keys():
            raise ValueError("替换地址为空或不存在，请核对 Word 原文地址")
        locations = {address: locations[address] for address in replace_addresses}

    for src_old, src_new in pairs:
        hits = Counter()
        for address, item in locations.items():
            paragraphs = [item] if isinstance(item, Paragraph) else item.paragraphs
            area = _REGIONS[address.partition(":")[0]]
            for p in paragraphs:
                if src_old in p.text:
                    hits[area] += replace_text(p, src_old, src_new)
        if hits:
            count += hits.total()
            detail = "、".join(f"{area} {n} 处" for area, n in hits.items())
            operations.append(f"替换「{src_old}」→「{src_new}」（{detail}）")

    if insert_after_paragraph is not None and insert_text.strip():
        if not 0 <= insert_after_paragraph < len(book.paragraphs):
            raise ValueError("insert_after_paragraph 段落索引超出范围")
        anchor = book.paragraphs[insert_after_paragraph]
        new_p = book.add_paragraph(insert_text.strip())
        anchor._p.addnext(new_p._p)
        operations.append(f"在第 {insert_after_paragraph + 1} 段后插入新段落")

    for extra in append_paragraphs or []:
        if extra.strip():
            book.add_paragraph(extra.strip())
            operations.append(f"文末追加段落：{extra.strip()[:24]}")

    targets = []
    target_desc = ""
    if paragraph is not None:
        targets = input_paragraphs[paragraph : end + 1]
        target_desc = (
            f"第 {paragraph + 1} 段" if paragraph == end else f"第 {paragraph + 1}–{end + 1} 段"
        )
    elif scope:
        if scope == "title":
            targets = input_paragraphs[:1]
            target_desc = "文档主标题"
        elif scope == "headings":
            targets = [
                p
                for i, p in enumerate(input_paragraphs)
                if p.text.strip() and p.style.name.lower().startswith("heading")
            ]
            target_desc = "各级标题段落"
        elif scope == "body":
            targets = [
                p
                for i, p in enumerate(input_paragraphs)
                if i > 0 and p.text.strip() and not p.style.name.lower().startswith("heading")
            ]
            target_desc = "正文段落"
        elif scope == "all":
            targets = [p for p in input_paragraphs if p.text.strip()]
            target_desc = "全文段落"
        else:
            raise ValueError("scope 支持 title、headings、body、all")

    if targets and has_style:
        for p in targets:
            apply_paragraph_style(
                p,
                bold=bold,
                italic=italic,
                underline=underline,
                alignment=alignment,
                font_name=font_name,
                font_size=font_size,
                line_spacing=line_spacing,
                first_line_indent_chars=first_line_indent_chars,
            )
        style_parts = []
        if font_name:
            style_parts.append(f"字体 {font_name}")
        if font_size is not None:
            style_parts.append(f"{font_size:g}pt")
        if bold is not None:
            style_parts.append("加粗" if bold else "取消加粗")
        if italic is not None:
            style_parts.append("斜体" if italic else "取消斜体")
        if underline is not None:
            style_parts.append("下划线" if underline else "取消下划线")
        if alignment:
            align_cn = {
                "left": "左对齐",
                "center": "居中",
                "right": "右对齐",
                "justify": "两端对齐",
            }.get(alignment, alignment)
            style_parts.append(align_cn)
        if line_spacing is not None:
            style_parts.append(
                f"{line_spacing:g} 倍行距" if line_spacing < 8 else f"行距 {line_spacing:g}pt"
            )
        if first_line_indent_chars is not None:
            style_parts.append(f"首行缩进 {first_line_indent_chars:g} 字符")
        operations.append(f"{target_desc}设置：{'、'.join(style_parts)}")

    if not operations:
        raise ValueError("没有找到待替换文本或有效排版操作")
    book.save(output)
    verified = Document(output)
    if {a: target_text(t) for a, t in word_targets(verified)} != {
        a: target_text(t) for a, t in word_targets(book)
    }:
        raise ValueError("Word 编辑回读校验失败")
    return operations, count
