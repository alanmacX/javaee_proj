from collections import Counter

from docx import Document
from docx.text.paragraph import Paragraph

from folio.documents.docx_advanced import (
    apply_table_layout,
    apply_track_changes,
    clone_table_rows,
    delete_table_rows,
    toggle_checkboxes,
    verify_track_changes,
)
from folio.documents.docx_media import (
    adjust_images_in_docx,
    embed_images_in_docx,
    verify_embedded_images,
)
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


_STYLE_FIELDS = (
    "bold",
    "italic",
    "underline",
    "alignment",
    "font_name",
    "font_size",
    "line_spacing",
    "first_line_indent_chars",
)


def _has_style_options(rule: dict) -> bool:
    return any(rule.get(field) is not None for field in _STYLE_FIELDS)


def _apply_style_rule(input_paragraphs, rule: dict, operations: list[str]) -> None:
    if not _has_style_options(rule):
        return
    paragraph = rule.get("paragraph")
    paragraph_end = rule.get("paragraph_end")
    scope = rule.get("scope")
    targets = []
    target_desc = ""
    if paragraph is not None:
        end = paragraph if paragraph_end is None else paragraph_end
        if not (0 <= paragraph <= end < len(input_paragraphs)):
            raise ValueError("段落索引超出范围")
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
                for p in input_paragraphs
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
    if not targets:
        return
    bold = rule.get("bold")
    italic = rule.get("italic")
    underline = rule.get("underline")
    alignment = rule.get("alignment")
    font_name = rule.get("font_name")
    font_size = rule.get("font_size")
    line_spacing = rule.get("line_spacing")
    first_line_indent_chars = rule.get("first_line_indent_chars")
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
    delete_paragraphs=None,
    images=None,
    adjust_images=None,
    clone_rows=None,
    delete_table_rows_spec=None,
    table_layouts=None,
    checkboxes=None,
    track_changes=None,
    styles=None,
):
    operations = []
    count = 0
    book = Document(source)
    # All indices and scopes refer to the input document, even after inserting paragraphs.
    input_paragraphs = list(book.paragraphs)
    drop_paragraphs = sorted(set(delete_paragraphs)) if delete_paragraphs else []
    if drop_paragraphs:
        if any(
            not isinstance(idx, int) or idx < 0 or idx >= len(input_paragraphs)
            for idx in drop_paragraphs
        ):
            raise ValueError("删除段落索引超出范围")
        if len(drop_paragraphs) >= len(input_paragraphs):
            raise ValueError("不能删除文档的全部段落")
        drop_addrs = {f"paragraph:{idx}" for idx in drop_paragraphs}
        for spec in images or ():
            if str(spec.get("address") or "").strip() in drop_addrs:
                raise ValueError("不能在待删除的段落上插入截图")
    top_rule = {
        "paragraph": paragraph,
        "paragraph_end": paragraph_end,
        "scope": scope,
        "bold": bold,
        "italic": italic,
        "underline": underline,
        "alignment": alignment,
        "font_name": font_name,
        "font_size": font_size,
        "line_spacing": line_spacing,
        "first_line_indent_chars": first_line_indent_chars,
    }
    has_style = _has_style_options(top_rule)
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

    _apply_style_rule(input_paragraphs, top_rule, operations)
    for rule in styles or ():
        _apply_style_rule(input_paragraphs, rule, operations)

    initial_shapes = len(book.inline_shapes)
    if images:
        operations.extend(embed_images_in_docx(book, list(images)))

    if adjust_images:
        operations.extend(adjust_images_in_docx(book, list(adjust_images)))

    if table_layouts:
        operations.extend(apply_table_layout(book, list(table_layouts)))

    if checkboxes:
        operations.extend(toggle_checkboxes(book, list(checkboxes)))

    if track_changes:
        operations.extend(apply_track_changes(book, list(track_changes)))

    for spec in clone_rows or ():
        operations.append(
            clone_table_rows(
                book,
                int(spec["table"]),
                int(spec["template_row"]),
                int(spec["count"]),
                insert_after_row=spec.get("insert_after_row"),
            )
        )

    for spec in delete_table_rows_spec or ():
        operations.append(delete_table_rows(book, int(spec["table"]), list(spec["rows"])))

    if drop_paragraphs:
        for idx in reversed(drop_paragraphs):
            p = input_paragraphs[idx]
            parent = p._element.getparent()
            if parent is not None:
                parent.remove(p._element)
        operations.append(f"删除第 {', '.join(str(i + 1) for i in drop_paragraphs)} 段")

    if not operations:
        raise ValueError("没有找到待替换文本或有效排版操作")
    book.save(output)
    verified = Document(output)
    if {a: target_text(t) for a, t in word_targets(verified)} != {
        a: target_text(t) for a, t in word_targets(book)
    }:
        raise ValueError("Word 编辑回读校验失败")
    if images:
        verify_embedded_images(output, initial_shapes + len(images))
    if track_changes:
        verify_track_changes(output)
    return operations, count
