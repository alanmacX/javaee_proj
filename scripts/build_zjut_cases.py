"""Generate realistic university-grade dual-session cases for 刘夫妻 into cases/zjut/."""

import shutil
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from PIL import Image, ImageDraw, ImageFont

from folio.documents.convert import office_to_pdf

ROOT = Path(__file__).resolve().parents[1] / "cases" / "zjut"


def _apply_font(run, east_asia: str = "宋体", ascii_font: str = "Arial") -> None:
    """Use a clean ASCII font alongside CJK so LibreOffice PDF export preserves exact digits."""
    run.font.name = ascii_font
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for theme_attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rfonts.attrib.pop(qn(theme_attr), None)
    rfonts.set(qn("w:ascii"), ascii_font)
    rfonts.set(qn("w:hAnsi"), ascii_font)
    rfonts.set(qn("w:eastAsia"), east_asia)


def _add_para(
    doc: Document,
    text: str,
    *,
    font_name: str = "宋体",
    size: float = 11.0,
    bold: bool = False,
    center: bool = False,
    color: tuple[int, int, int] | None = None,
    space_after: float = 4,
):
    p = doc.add_paragraph()
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.line_spacing = 1.3
    p.paragraph_format.space_after = Pt(space_after)
    run = p.add_run(text)
    run.bold = bold
    run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = RGBColor(*color)
    _apply_font(run, font_name)
    return p


def _add_bottom_rule(paragraph, color_hex: str = "B91C1C", sz: str = "18") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), sz)
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), color_hex)
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def _shade_cell(cell, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)
    tc_pr.append(shd)


def _set_cell(
    cell, text: str, *, bold: bool = False, center: bool = False, fill: str = "", size: float = 10.0
) -> None:
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(2)
    if center:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(text)
    run.bold = bold
    run.font.size = Pt(size)
    _apply_font(run, "黑体" if bold else "宋体")
    if fill:
        _shade_cell(cell, fill)


def _populate_grid(table, rows: list[tuple[str, ...]], *, header_row: bool = True) -> None:
    for r_idx, vals in enumerate(rows):
        is_head = header_row and r_idx == 0
        for c_idx, val in enumerate(vals):
            _set_cell(
                table.rows[r_idx].cells[c_idx],
                val,
                bold=is_head,
                center=is_head,
                fill="EDF2F8" if is_head else "",
            )


def _render_docx_to_pdf(builder, output_pdf: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_docx = Path(tmp) / f"{output_pdf.stem}.docx"
        doc = Document()
        builder(doc)
        doc.save(tmp_docx)
        office_to_pdf(tmp_docx, output_pdf)


def _build_zongce_rules_pdf(output_pdf: Path) -> None:
    def build(doc: Document):
        _add_para(
            doc,
            "浙江工业大学计算机科学与技术学院文件",
            font_name="黑体",
            size=16,
            bold=True,
            center=True,
            color=(185, 28, 28),
        )
        doc_no = _add_para(doc, "浙工大计院学〔2025〕18 号", size=10.5, center=True, space_after=6)
        _add_bottom_rule(doc_no)
        _add_para(
            doc,
            "关于印发《本科生综合素质测评（创新实践与竞赛专利模块）实施细则》的通知",
            font_name="黑体",
            size=12.5,
            bold=True,
            center=True,
        )
        _add_para(doc, "第一章  总则与认定红线", font_name="黑体", size=11.5, bold=True)
        _add_para(
            doc,
            "第一条  为规范学院本科生综合素质测评中创新实践、学科竞赛、专利及科研成果加分认定，"
            "依据《浙江工业大学本科学生综合素质测评条例》，结合本院专业特点制定本细则。",
        )
        _add_para(
            doc,
            "第二条  有效周期：2025-2026 学年认定成果取得时间须在 2025 年 9 月 1 日至 "
            "2026 年 8 月 31 日（2025-09-01 至 2026-08-31）之间，往年过期材料不予计分。",
        )
        _add_para(
            doc,
            "第三条  署名规范：申报成果的第一署名/第一申请单位必须为“浙江工业大学”或“浙江工业大学"
            "计算机科学与技术学院”，且学生本人须位列正式获奖名单或发明人名单。",
        )
        _add_para(
            doc,
            "第四条  不重复计分原则：同一作品在多级赛事获奖按最高奖项计一次；"
            "发明专利受理阶段计分后，后续获得授权时仅补计差额。",
        )
        _add_para(doc, "第二章  创新实践加分分值标准", font_name="黑体", size=11.5, bold=True)
        tbl = doc.add_table(rows=6, cols=4)
        tbl.style = "Table Grid"
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        _populate_grid(
            tbl,
            [
                ("成果类别", "级别与认定条件", "基础分值", "团队/位次折算说明"),
                (
                    "高水平学科竞赛",
                    "国家级一等奖 / 金奖",
                    "12.0 分",
                    "个人赛或第一完成人计 100%，第二、三位计 60%、40%",
                ),
                (
                    "高水平学科竞赛",
                    "省级一等奖（含蓝桥杯、计设省一）",
                    "6.0 分",
                    "个人赛或第一完成人计 100%，其余成员按系数折算",
                ),
                (
                    "高水平学科竞赛",
                    "省级二等奖 / 校级一等奖",
                    "3.0 分 / 1.5 分",
                    "须列入学校学科竞赛目录",
                ),
                (
                    "国家发明专利",
                    "已授权发明专利（第一单位浙工大）",
                    "8.0 分",
                    "学生第一或教师第一学生第二按 100% 认定",
                ),
                (
                    "国家发明专利",
                    "进入实质审查或取得受理通知书",
                    "3.0 分",
                    "须附国家知识产权局受理通知书（含申请号与发明人）",
                ),
            ],
        )
        _add_para(doc, "第三章  申报材料与填报要求", font_name="黑体", size=11.5, bold=True)
        _add_para(
            doc,
            "第五条  申请人须填写《浙江工业大学本科生综合素质测评（创新与竞赛专利类）申请表》，"
            "勾清申报类别，列明成果名称、证书或受理号、取得日期及拟申请加分并计算合计分值。",
        )
        _add_para(
            doc,
            "第六条  佐证截图要求：申请表末“证明材料截图”栏须直接嵌入对应有效证书或受理通知书"
            "原件截图（过期页不得附入）；个人联系方式等未核实字段须留空待核对，严禁凭空编造。",
        )
        _add_para(
            doc,
            "浙江工业大学计算机科学与技术学院（软件学院）\n2025 年 9 月 10 日",
            size=10.5,
        )

    _render_docx_to_pdf(build, output_pdf)


def _build_awards_bundle_pdf(output_pdf: Path) -> None:
    def build(doc: Document):
        # Page 1: Bordered award certificate layout
        cert = doc.add_table(rows=1, cols=1)
        cert.style = "Table Grid"
        cert.alignment = WD_TABLE_ALIGNMENT.CENTER
        cell = cert.rows[0].cells[0]
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r1 = p.add_run("\n第十七届蓝桥杯全国软件和信息技术专业人才大赛\n\n获  奖  证  书\n\n")
        r1.bold = True
        r1.font.size = Pt(15)
        _apply_font(r1, "黑体")

        body_lines = [
            "浙江工业大学  刘夫妻  同学：",
            "在第十七届蓝桥杯全国软件和信息技术专业人才大赛（个人赛）",
            "Java 软件开发大学 A 组浙江省赛区比赛中成绩优异，荣获",
            "浙江省赛区一等奖",
            "特发此证，以资鼓励。",
            "",
            "证书编号：LQ2026ZJ0418          获奖日期：2026-05-18",
            "颁发单位：工业和信息化部人才交流中心（蓝桥杯大赛组委会）",
            "学院备案：计算机科学与技术学院、软件学院    专业班级：软件工程2301班",
            "学号：202306010118    指导教师：陈明远\n",
        ]
        for line in body_lines:
            bp = cell.add_paragraph()
            bp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            br = bp.add_run(line)
            br.bold = line == "浙江省赛区一等奖"
            is_meta = line.startswith(("学院备案：", "学号："))
            br.font.size = Pt(13 if line == "浙江省赛区一等奖" else (9.5 if is_meta else 11))
            _apply_font(br, "黑体" if line == "浙江省赛区一等奖" else "宋体")

        doc.add_page_break()

        # Page 2: Authentic CNIPA Patent Acceptance Notice table
        _add_para(doc, "国 家 知 识 产 权 局", font_name="黑体", size=14, bold=True, center=True)
        _add_para(doc, "专利申请受理通知书", font_name="黑体", size=15, bold=True, center=True)
        _add_para(
            doc,
            "发文日：2026 年 04 月 15 日          发文序号：2026041200891420",
            size=10,
        )
        notice = doc.add_table(rows=6, cols=4)
        notice.style = "Table Grid"
        notice.alignment = WD_TABLE_ALIGNMENT.CENTER
        rows = [
            ("申请号", "202610482915.6", "申请日", "2026-04-12"),
            (
                "发明创造名称",
                "面向多源非结构化文档的智能核验与写回方法",
                "专利类型",
                "发明专利",
            ),
            ("申请人", "浙江工业大学", "邮政编码", "310014"),
            ("发明人", "陈明远；刘夫妻", "第一单位", "浙江工业大学"),
            (
                "专利代理机构",
                "杭州求是专利代理事务所（普通合伙）",
                "代理机构代码",
                "33228",
            ),
            (
                "审查意见",
                "根据专利法及其实施细则规定，上述申请文件齐备，经初步核对予以受理。",
                "审验部门",
                "初审及流程管理部",
            ),
        ]
        for r_idx, (k1, v1, k2, v2) in enumerate(rows):
            _set_cell(notice.rows[r_idx].cells[0], k1, bold=True, fill="EDF2F8")
            _set_cell(notice.rows[r_idx].cells[1], v1)
            _set_cell(notice.rows[r_idx].cells[2], k2, bold=True, fill="EDF2F8")
            _set_cell(notice.rows[r_idx].cells[3], v2)
        _add_para(
            doc,
            "提示：请妥善保管本受理通知书及申请号，并在规定期限内缴纳申请费及实质审查费。",
            size=9.5,
        )

        doc.add_page_break()

        # Page 3: Outdated 2024 school-level contest record
        _add_para(
            doc,
            "校内程序设计竞赛参赛证明（历史存档）",
            font_name="黑体",
            size=14,
            bold=True,
            center=True,
        )
        old_tbl = doc.add_table(rows=4, cols=2)
        old_tbl.style = "Table Grid"
        _populate_grid(
            old_tbl,
            [
                ("项目", "记录详情"),
                ("参赛学生", "刘夫妻（浙江工业大学）"),
                (
                    "赛事与结果",
                    "2024 年校内程序设计新手赛 · 参与鼓励奖（编号 ZJUT2024112009）",
                ),
                (
                    "取得日期",
                    "2024-11-20（说明：早于 2025-09-01 学年认定周期，仅供历史留档）",
                ),
            ],
        )

    _render_docx_to_pdf(build, output_pdf)


def _pick_cjk_font(size: int):
    for path in (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
    ):
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _build_certificate_png(output_png: Path) -> None:
    img = Image.new("RGB", (960, 640), (252, 249, 242))
    draw = ImageDraw.Draw(img)
    draw.rectangle((24, 24, 936, 616), outline=(168, 124, 52), width=6)
    draw.rectangle((38, 38, 922, 602), outline=(210, 178, 112), width=2)

    title_font = _pick_cjk_font(34)
    sub_font = _pick_cjk_font(26)
    body_font = _pick_cjk_font(22)
    draw.text((190, 82), "第十七届蓝桥杯全国软件大赛", fill=(30, 41, 59), font=title_font)
    draw.text((370, 140), "获 奖 证 书", fill=(165, 42, 42), font=sub_font)
    for idx, line in enumerate(
        (
            "获奖人：刘夫妻",
            "学  校：浙江工业大学",
            "奖  项：浙江省赛区一等奖（Java A组）",
            "编  号：LQ2026ZJ0418",
            "日  期：2026-05-18",
        )
    ):
        draw.text((140, 225 + idx * 54), line, fill=(30, 41, 59), font=body_font)
    draw.ellipse((680, 410, 830, 560), outline=(196, 40, 40), width=5)
    draw.text((712, 470), "组委会印", fill=(196, 40, 40), font=body_font)
    img.save(output_png, format="PNG")


def _build_zongce_template_docx(output_docx: Path) -> None:
    doc = Document()
    _add_para(
        doc,
        "浙江工业大学本科生综合素质测评（创新与竞赛专利类）申请表",
        font_name="黑体",
        size=14.5,
        bold=True,
        center=True,
    )
    _add_para(
        doc,
        "填表说明：1. 本表仅填报 2025-09-01 至 2026-08-31 内取得且第一单位为浙江工业大学的成果；"
        "2. 缺项或未确认信息留空待补；3. 表末须附证明材料清晰截图。",
        size=9.5,
    )

    info = doc.add_table(rows=3, cols=4)
    info.style = "Table Grid"
    info.alignment = WD_TABLE_ALIGNMENT.CENTER
    for r_idx, row_vals in enumerate(
        (
            ("姓名", "{{姓名}}", "学号", "{{学号}}"),
            ("所属学院", "{{学院}}", "专业班级", "{{专业班级}}"),
            ("联系电话", "{{联系电话}}", "指导教师", "{{指导教师}}"),
        )
    ):
        for c_idx, val in enumerate(row_vals):
            is_label = c_idx % 2 == 0
            _set_cell(
                info.rows[r_idx].cells[c_idx],
                val,
                bold=is_label,
                fill="EDF2F8" if is_label else "",
            )

    _add_para(doc, "申报类别（可多选）：☐学科竞赛  ☐发明专利  ☐学术论文", size=10.5)

    detail = doc.add_table(rows=3, cols=6)
    detail.style = "Table Grid"
    detail.alignment = WD_TABLE_ALIGNMENT.CENTER
    detail.rows[0].cells[0].merge(detail.rows[0].cells[5])
    _set_cell(
        detail.rows[0].cells[0],
        "创新实践与竞赛专利申报明细",
        bold=True,
        center=True,
        fill="E2E8F0",
    )
    detail._tbl.tr_lst[1].get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    headers = ("序号", "成果名称", "类别与级别", "证书或受理号", "取得日期", "拟申请加分")
    for c_idx, h in enumerate(headers):
        _set_cell(detail.rows[1].cells[c_idx], h, bold=True, center=True, fill="EDF2F8")

    _add_para(doc, "拟申请创新实践加分合计：{{加分合计}} 分", bold=True, size=10.5)

    review = doc.add_table(rows=4, cols=2)
    review.style = "Table Grid"
    review.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_cell(review.rows[0].cells[0], "证明材料说明", bold=True, fill="EDF2F8")
    _set_cell(
        review.rows[0].cells[1],
        "证明材料截图（须附对应证书/受理书截图）",
        bold=True,
        fill="EDF2F8",
    )
    _set_cell(review.rows[1].cells[0], "{{证明材料说明}}")
    _set_cell(review.rows[1].cells[1], "{{证明材料截图}}")
    review.rows[2].cells[0].merge(review.rows[2].cells[1])
    _set_cell(
        review.rows[2].cells[0],
        "本人承诺：以上填写内容及所附证明材料均真实有效。  "
        "申请人签名：____________  日期：2026年__月__日",
    )
    _set_cell(review.rows[3].cells[0], "班级评议小组初审意见：\n\n组长签字：", fill="F8FAFC")
    _set_cell(
        review.rows[3].cells[1],
        "学院学工办复核意见：\n\n复核人签字（公章）：",
        fill="F8FAFC",
    )

    doc.save(output_docx)


def _build_invoices_pdf(output_pdf: Path) -> None:
    def build(doc: Document):
        # Page 1: Electronic VAT Invoice (no patent number -> cross-session!)
        _add_para(
            doc,
            "浙江增值税电子普通发票",
            font_name="黑体",
            size=14.5,
            bold=True,
            center=True,
        )
        _add_para(
            doc,
            "发票代码：033002500111      发票号码：26332000000184920112      开票日期：2026-04-20",
            size=9.5,
        )
        inv = doc.add_table(rows=6, cols=4)
        inv.style = "Table Grid"
        inv.alignment = WD_TABLE_ALIGNMENT.CENTER
        _set_cell(inv.rows[0].cells[0], "购买方名称", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[0].cells[1], "浙江工业大学")
        _set_cell(inv.rows[0].cells[2], "纳税人识别号", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[0].cells[3], "12330000470003224U", size=9.0)
        _set_cell(inv.rows[1].cells[0], "货物或应税劳务名称", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[1].cells[1], "金额（不含税）", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[1].cells[2], "税率", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[1].cells[3], "税额", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[2].cells[0], "*代理服务*发明专利申请代理费及官费")
        _set_cell(inv.rows[2].cells[1], "3018.87")
        _set_cell(inv.rows[2].cells[2], "6%")
        _set_cell(inv.rows[2].cells[3], "181.13")
        _set_cell(inv.rows[3].cells[0], "价税合计（大写）", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[3].cells[1], "叁仟贰佰元整")
        _set_cell(inv.rows[3].cells[2], "（小写）", bold=True, fill="EDF2F8")
        _set_cell(inv.rows[3].cells[3], "3200.00 元", bold=True)
        _set_cell(inv.rows[4].cells[0], "销售方名称", bold=True, fill="EDF2F8")
        inv.rows[4].cells[1].merge(inv.rows[4].cells[3])
        _set_cell(
            inv.rows[4].cells[1],
            "杭州求是专利代理事务所（普通合伙）（税号：91330106MA28XX901K）",
        )
        _set_cell(inv.rows[5].cells[0], "备注", bold=True, fill="EDF2F8")
        inv.rows[5].cells[1].merge(inv.rows[5].cells[3])
        _set_cell(
            inv.rows[5].cells[1],
            "对应发明名称《面向多源非结构化文档的智能核验与写回方法》，发明人陈明远、刘夫妻。",
        )

        doc.add_page_break()

        # Page 2: Non-tax electronic receipt for competition registration
        _add_para(
            doc,
            "浙江省财政电子票据（学科竞赛报名费）",
            font_name="黑体",
            size=14.5,
            bold=True,
            center=True,
        )
        _add_para(
            doc,
            "票据代码：33060226      票据号码：263300918274      开票日期：2026-03-15",
            size=9.5,
        )
        rec = doc.add_table(rows=4, cols=4)
        rec.style = "Table Grid"
        rec.alignment = WD_TABLE_ALIGNMENT.CENTER
        _set_cell(rec.rows[0].cells[0], "交款人", bold=True, fill="EDF2F8")
        _set_cell(rec.rows[0].cells[1], "浙江工业大学")
        _set_cell(rec.rows[0].cells[2], "参赛学生", bold=True, fill="EDF2F8")
        _set_cell(rec.rows[0].cells[3], "刘夫妻")
        _set_cell(rec.rows[1].cells[0], "收费项目名称", bold=True, fill="EDF2F8")
        rec.rows[1].cells[1].merge(rec.rows[1].cells[2])
        _set_cell(rec.rows[1].cells[1], "第十七届蓝桥杯全国软件和信息技术专业人才大赛报名费")
        _set_cell(rec.rows[1].cells[3], "300.00 元", bold=True)
        _set_cell(rec.rows[2].cells[0], "经费来源信息", bold=True, fill="EDF2F8")
        rec.rows[2].cells[1].merge(rec.rows[2].cells[3])
        _set_cell(rec.rows[2].cells[1], "依托项目经费本编号：KYY20260812；项目编号：2026ZJUT102。")
        _set_cell(rec.rows[3].cells[0], "开票单位", bold=True, fill="EDF2F8")
        rec.rows[3].cells[1].merge(rec.rows[3].cells[3])
        _set_cell(rec.rows[3].cells[1], "工业和信息化部人才交流中心（电子票据核验有效）")

    _render_docx_to_pdf(build, output_pdf)


def _build_baoxiao_exemplar_xlsx(output_xlsx: Path) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "报销明细"

    thin = Side(border_style="thin", color="94A3B8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill(fill_type="solid", fgColor="EDF2F8")

    sheet["A1"] = "浙江工业大学专利与竞赛经费报销明细表（2025年范例）"
    sheet["A1"].font = Font(name="PingFang SC", size=13, bold=True)
    sheet["A1"].alignment = Alignment(horizontal="center", vertical="center")
    sheet.merge_cells("A1:F1")
    sheet.row_dimensions[1].height = 28

    headers = ["序号", "费用类别", "对应成果及编号", "发票号码", "报销金额(元)", "备注"]
    sheet.append(headers)
    for col in range(1, 7):
        c = sheet.cell(row=2, column=col)
        c.font = Font(name="PingFang SC", size=10.5, bold=True)
        c.fill = header_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border

    for r_idx, vals in enumerate(
        (
            [
                1,
                "专利代理费",
                "示例专利（ZL202510001234.5）",
                "25331000000011223344",
                2800.0,
                "2025年旧范例",
            ],
            [2, "学科竞赛报名费", "第十六届蓝桥杯报名费", "253300112233", 300.0, "2025年旧范例"],
        ),
        start=3,
    ):
        for c_idx, v in enumerate(vals, start=1):
            c = sheet.cell(row=r_idx, column=c_idx, value=v)
            c.border = border
            if c_idx == 5:
                c.number_format = "#,##0.00"
                c.alignment = Alignment(horizontal="right", vertical="center")

    sheet["A5"] = "合计"
    sheet["E5"] = "=SUM(E3:E4)"
    sheet["E5"].number_format = "#,##0.00"
    for col in range(1, 7):
        c = sheet.cell(row=5, column=col)
        c.font = Font(name="PingFang SC", size=10.5, bold=True)
        c.fill = header_fill
        c.border = border

    for col_letter, w in {"A": 8, "B": 18, "C": 36, "D": 24, "E": 15, "F": 20}.items():
        sheet.column_dimensions[col_letter].width = w

    book.save(output_xlsx)
    book.close()


def _build_baoxiao_booking_docx(output_docx: Path) -> None:
    doc = Document()
    _add_para(
        doc,
        "浙江工业大学计划财务处网上预约报账单（专利与竞赛类）",
        font_name="黑体",
        size=14.5,
        bold=True,
        center=True,
    )
    _add_para(doc, "预约单号：系统自动生成        币种：人民币（元）", size=9.5)
    _add_para(
        doc,
        "填表说明：1. 发票抬头须为“浙江工业大学”；2. 报账摘要须写清专利申请号、发明名称、"
        "经费本编号及项目编号；3. 金额按发票价税合计填报，并在表内附发票凭证截图。",
        size=9.5,
    )
    table = doc.add_table(rows=7, cols=4)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for r_idx, row_vals in enumerate(
        (
            ("经办/申报学生", "{{姓名}}", "学号", "{{学号}}"),
            ("所属学院", "{{学院}}", "发票抬头", "{{发票抬头}}"),
            ("经费本编号", "{{经费本编号}}", "项目编号", "{{项目编号}}"),
            ("报销总金额（元）", "{{报销总金额}}", "附件发票张数", "{{发票张数}}"),
        )
    ):
        for c_idx, val in enumerate(row_vals):
            is_label = c_idx % 2 == 0
            _set_cell(
                table.rows[r_idx].cells[c_idx],
                val,
                bold=is_label,
                fill="EDF2F8" if is_label else "",
            )

    table.rows[4].cells[1].merge(table.rows[4].cells[3])
    _set_cell(
        table.rows[4].cells[0],
        "报账摘要（须含专利申请号及成果名称）",
        bold=True,
        fill="EDF2F8",
    )
    _set_cell(table.rows[4].cells[1], "{{报账摘要}}")

    table.rows[5].cells[1].merge(table.rows[5].cells[3])
    _set_cell(table.rows[5].cells[0], "电子发票凭证截图", bold=True, fill="EDF2F8")
    _set_cell(table.rows[5].cells[1], "{{发票截图}}")

    table.rows[6].cells[0].merge(table.rows[6].cells[3])
    _set_cell(
        table.rows[6].cells[0],
        "项目负责人签字：__________    学院科研/教务审核：__________    "
        "计财处复核：__________",
        fill="F8FAFC",
    )
    doc.save(output_docx)


def build_all(base_dir: Path = ROOT) -> list[Path]:
    files_dir = base_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    # Clean up legacy split subdirectories so Finder Cmd+A grabs all 7 files in one shot
    for legacy in ("session1_zongce", "session2_baoxiao"):
        legacy_dir = base_dir / legacy
        if legacy_dir.exists():
            shutil.rmtree(legacy_dir)

    outputs = [
        files_dir / "浙江工业大学计算机学院本科学生综合素质测评办法（创新实践加分细则）.pdf",
        files_dir / "刘夫妻_2025-2026学年竞赛与专利证明汇编.pdf",
        files_dir / "刘夫妻_竞赛证书原件照片.png",
        files_dir / "浙江工业大学本科生综合素质测评（创新与竞赛专利类）申请表.docx",
        files_dir / "刘夫妻_2026年专利与竞赛费用发票凭证.pdf",
        files_dir / "浙江工业大学专利与竞赛经费报销明细表_去年范例.xlsx",
        files_dir / "浙江工业大学计划财务处网上预约报账单（专利与竞赛类）.docx",
    ]
    _build_zongce_rules_pdf(outputs[0])
    _build_awards_bundle_pdf(outputs[1])
    _build_certificate_png(outputs[2])
    _build_zongce_template_docx(outputs[3])
    _build_invoices_pdf(outputs[4])
    _build_baoxiao_exemplar_xlsx(outputs[5])
    _build_baoxiao_booking_docx(outputs[6])
    return outputs


if __name__ == "__main__":
    for p in build_all():
        print(f"OK: {p.relative_to(ROOT.parent.parent)} ({p.stat().st_size} bytes)")
