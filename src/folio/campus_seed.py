"""Pure campus scenario sample pack (innovation project, competition awards, course records)."""

import io

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from folio.documents import set_east_asia_font
from folio.store import Store


def _project_report_docx() -> bytes:
    doc = Document()
    title = doc.add_paragraph()
    title_run = title.add_run("大学生创新创业训练计划阶段进展报告")
    title_run.bold = True
    title_run.font.size = Pt(15)
    set_east_asia_font(title_run, "宋体")

    doc.add_paragraph(
        "一、项目概况：本项目名称为《基于大语言模型的校园文档理解与多源数据融合系统》，"
        "项目编号为 202611451023，立项级别为省级大学生创新创业训练计划项目，"
        "所属学院为金陵科技学院软件工程学院，执行周期为 2026-05-01 至 2027-05-01。"
    )
    doc.add_paragraph(
        "二、团队与指导情况：指导教师为陈明远副教授。项目负责人为高焱（学号 2306010123），"
        "负责校园填报场景调研、交互界面设计与前端组件开发；核心成员为蒋徐杰（学号 2306010124），"
        "负责后端 FastAPI 接口、Deep Agents 调度配置及多格式文档读写校验工具。"
    )
    doc.add_paragraph(
        "三、阶段性研发进展：目前文档助手原型已完成 DOCX、XLSX、MD、TXT 四类文档统一地址索引，"
        "实现字段级原文引用核查、缺失项交互补全与结构化提取入库，支持跨任务复用个人资料。"
    )

    table = doc.add_table(rows=5, cols=4)
    table.style = "Table Grid"
    rows = [
        ("预算科目", "批准经费", "已执行金额", "结余说明"),
        ("算力与模型接口服务", "5000 元", "3600 元", "用于多源文档理解与填表测试"),
        ("软件著作权与测试材料", "4000 元", "2800 元", "已完成软著受理与样本集构建"),
        ("学术交流与差旅", "3000 元", "1400 元", "用于省级竞赛答辩展示"),
        ("经费合计", "12000 元", "7800 元", "当前结余 4200 元，执行正常"),
    ]
    for r_idx, row_vals in enumerate(rows):
        for c_idx, val in enumerate(row_vals):
            cell = table.rows[r_idx].cells[c_idx]
            p = cell.paragraphs[0]
            run = p.add_run(val)
            run.bold = r_idx == 0
            run.font.size = Pt(10.5)
            set_east_asia_font(run, "宋体")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _course_grades_xlsx() -> bytes:
    book = Workbook()
    s1 = book.active
    s1.title = "专业核心课成绩"
    s1.append(
        [
            "学号",
            "姓名",
            "专业班级",
            "软件工程导论",
            "JavaEE企业级开发",
            "数据库系统原理",
            "核心课均分",
        ]
    )
    s1.append(["2306010123", "高焱", "23软件工程(1)班", 92, 94, 90, "=ROUND(AVERAGE(D2:F2),1)"])
    s1.append(["2306010124", "蒋徐杰", "23软件工程(1)班", 90, 95, 91, "=ROUND(AVERAGE(D3:F3),1)"])

    s2 = book.create_sheet("创新实践学时")
    s2.append(["姓名", "学号", "实践项目名称", "认定日期", "认定学时"])
    s2.append(["高焱", "2306010123", "省级大创项目阶段研究与原型设计", "2026-10-20", 32])
    s2.append(["蒋徐杰", "2306010124", "省级大创项目后端与文档工具开发", "2026-10-20", 32])
    s2.append(["高焱", "2306010123", "JavaEE综合课程设计实训", "2026-11-15", 16])
    s2.append(["蒋徐杰", "2306010124", "JavaEE综合课程设计实训", "2026-11-15", 16])
    s2.append(["团队合计", "", "", "", "=SUM(E2:E5)"])

    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def _competition_awards_md() -> bytes:
    content = """# 团队学科竞赛获奖与科研成果清单

## 一、学科竞赛获奖
1. **第十七届蓝桥杯全国软件和信息技术专业人才大赛**
   - 获奖等级：江苏赛区一等奖
   - 证书编号：LQ2026JS0819
   - 获奖日期：2026-05-18
   - 获奖成员：高焱、蒋徐杰
2. **第十九届中国大学生计算机设计大赛**
   - 参赛赛道：人工智能应用（大模型实践）
   - 获奖等级：江苏省级二等奖
   - 证书编号：JSJDS20260412
   - 获奖作品：Folio 校园文档理解与多源融合工作台
   - 获奖日期：2026-07-22

## 二、知识产权与工程成果
- **计算机软件著作权**：《校园非结构化文档理解与智能填报系统 V1.0》
- 著作权人：金陵科技学院（开发完成人：高焱、蒋徐杰）
- 登记受理号：2026SR0945120
- 受理日期：2026-09-30
"""
    return content.encode("utf-8")


def _team_contacts_txt() -> bytes:
    content = """软件工程课设与大创团队成员信息
专业：软件工程
实验室：江宁校区科技楼 A406

1. 项目负责人：高焱
   学号：2306010123
   专业班级：23软件工程(1)班
   联系电话：13851902301
   电子邮箱：gaoyan23@jit.edu.cn
   分工：需求分析、前端界面设计、汇报演示

2. 核心成员：蒋徐杰
   学号：2306010124
   专业班级：23软件工程(1)班
   联系电话：13951902302
   电子邮箱：jiangxujie23@jit.edu.cn
   分工：后端接口、Agent 编排、数据库与文档工具
"""
    return content.encode("utf-8")


def _acceptance_template_docx() -> bytes:
    doc = Document()
    heading = doc.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    h_run = heading.add_run("软件工程课程设计与大创项目结题登记表")
    h_run.bold = True
    h_run.font.size = Pt(16)
    set_east_asia_font(h_run, "黑体")

    sub = doc.add_paragraph("填报学院：{{填报学院}}")
    sub.alignment = WD_ALIGN_PARAGRAPH.LEFT

    table = doc.add_table(rows=8, cols=4)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    layout = [
        ("项目名称", "{{项目名称}}", "项目编号", "{{项目编号}}"),
        ("项目级别", "{{项目级别}}", "指导教师", "{{指导教师}}"),
        ("项目负责人", "{{项目负责人}}", "负责人学号", "{{负责人学号}}"),
        ("联系电话", "{{联系电话}}", "电子邮箱", "{{电子邮箱}}"),
        ("核心成员及学号", "{{核心成员及学号}}", "实验室地点", "{{实验室地点}}"),
        ("批准经费", "{{批准经费}}", "已执行经费", "{{已执行经费}}"),
    ]
    for r_idx, vals in enumerate(layout):
        for c_idx, text in enumerate(vals):
            cell = table.rows[r_idx].cells[c_idx]
            p = cell.paragraphs[0]
            run = p.add_run(text)
            run.bold = c_idx in {0, 2}
            run.font.size = Pt(10.5)
            set_east_asia_font(run, "宋体")

    # Merged wide rows for achievements and project summary
    r6 = table.rows[6]
    r6.cells[0].paragraphs[0].add_run("代表性竞赛与软著成果").bold = True
    set_east_asia_font(r6.cells[0].paragraphs[0].runs[0], "宋体")
    merged_6 = r6.cells[1].merge(r6.cells[3])
    m6_run = merged_6.paragraphs[0].add_run("{{代表性竞赛与软著成果}}")
    m6_run.font.size = Pt(10.5)
    set_east_asia_font(m6_run, "宋体")

    r7 = table.rows[7]
    r7.cells[0].paragraphs[0].add_run("阶段研发总结").bold = True
    set_east_asia_font(r7.cells[0].paragraphs[0].runs[0], "宋体")
    merged_7 = r7.cells[1].merge(r7.cells[3])
    m7_run = merged_7.paragraphs[0].add_run("{{阶段研发总结}}")
    m7_run.font.size = Pt(10.5)
    set_east_asia_font(m7_run, "宋体")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _competition_template_xlsx() -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "竞赛报名与学分认定"

    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    label_fill = PatternFill(fill_type="solid", fgColor="EDF2F8")
    title_font = Font(name="PingFang SC", size=14, bold=True)
    bold_font = Font(name="PingFang SC", size=10.5, bold=True)
    body_font = Font(name="PingFang SC", size=10.5)

    sheet["A1"] = "软件工程学院学科竞赛报名与实践学分认定表"
    sheet["A1"].font = title_font
    sheet["A1"].alignment = Alignment(horizontal="center", vertical="center")
    sheet.merge_cells("A1:F1")
    sheet.row_dimensions[1].height = 28

    meta_rows = [
        (2, "依托项目名称", "{{依托项目名称}}", "项目编号", "{{项目编号}}"),
        (3, "指导教师", "{{指导教师}}", "指导教师工号", "{{指导教师工号}}"),
        (4, "已获省级以上奖项", "{{已获省级以上奖项}}", "软著登记受理号", "{{软著登记受理号}}"),
    ]
    for r, k1, v1, k2, v2 in meta_rows:
        sheet[f"A{r}"] = k1
        sheet[f"A{r}"].font = bold_font
        sheet[f"A{r}"].fill = label_fill
        sheet[f"B{r}"] = v1
        sheet[f"B{r}"].font = body_font
        sheet.merge_cells(f"B{r}:C{r}")
        sheet[f"D{r}"] = k2
        sheet[f"D{r}"].font = bold_font
        sheet[f"D{r}"].fill = label_fill
        sheet[f"E{r}"] = v2
        sheet[f"E{r}"].font = body_font
        sheet.merge_cells(f"E{r}:F{r}")
        sheet.row_dimensions[r].height = 22

    headers = ["角色", "姓名", "学号", "专业班级", "JavaEE成绩", "联系电话"]
    for c_idx, h in enumerate(headers, start=1):
        cell = sheet.cell(row=5, column=c_idx, value=h)
        cell.font = bold_font
        cell.fill = label_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[5].height = 24

    sheet["A6"] = "项目负责人"
    sheet["A7"] = "核心成员"
    for r in (6, 7):
        sheet[f"A{r}"].font = body_font
        for col in ("B", "C", "D", "E", "F"):
            sheet[f"{col}{r}"] = ""
            sheet[f"{col}{r}"].font = body_font
        sheet.row_dimensions[r].height = 22

    sheet["A8"] = "JavaEE课程平均分"
    sheet["A8"].font = bold_font
    sheet["A8"].fill = label_fill
    sheet.merge_cells("A8:D8")
    sheet["E8"] = "=AVERAGE(E6:E7)"
    sheet["E8"].font = bold_font
    sheet.merge_cells("E8:F8")
    sheet.row_dimensions[8].height = 22

    for r in range(1, 9):
        for c in range(1, 7):
            sheet.cell(row=r, column=c).border = border

    widths = {"A": 18, "B": 16, "C": 16, "D": 18, "E": 16, "F": 18}
    for col_letter, width in widths.items():
        sheet.column_dimensions[col_letter].width = width

    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def campus_sample_files() -> tuple[list[tuple[str, str, bytes]], list[tuple[str, str]]]:
    """Return [(filename, role, bytes), ...] and [(memory_label, memory_value), ...]."""
    files = [
        ("大创项目立项与阶段进展报告.docx", "source", _project_report_docx()),
        ("软件工程课程成绩与实践学时表.xlsx", "source", _course_grades_xlsx()),
        ("学科竞赛获奖与成果清单.md", "source", _competition_awards_md()),
        ("团队通讯录与申报说明.txt", "source", _team_contacts_txt()),
        ("软件工程课程设计与大创结题登记表.docx", "template", _acceptance_template_docx()),
        ("学科竞赛团队报名与学分认定表.xlsx", "template", _competition_template_xlsx()),
    ]
    memories = [
        (
            "填表偏好",
            "阶段总结控制在 120 字以内，日期统一用 YYYY-MM-DD。",
        ),
        (
            "院系班级",
            "金陵科技学院软件工程学院 23软件工程(1)班",
        ),
    ]
    return files, memories


def seed_campus_workspace(store: Store, workspace: str) -> dict:
    """Idempotently populate a workspace with the 4-format campus dataset and 2 templates."""
    existing = {d["name"] for d in store.documents(workspace)}
    existing_mem = {m["label"] for m in store.memories(workspace)}
    files, memories = campus_sample_files()

    added_sources = 0
    added_templates = 0
    added_memories = 0
    first_template_id = None

    for name, role, content in files:
        if name in existing:
            continue
        created = store.add_document(workspace, name, role, content)
        if role == "template":
            added_templates += 1
            if first_template_id is None:
                first_template_id = created["id"]
        else:
            added_sources += 1

    for label, value in memories:
        if label in existing_mem:
            continue
        store.remember(workspace, label, value)
        added_memories += 1

    if first_template_id is None:
        templates = [d for d in store.documents(workspace) if d["role"] == "template"]
        if templates:
            first_template_id = templates[0]["id"]

    return {
        "added_sources": added_sources,
        "added_templates": added_templates,
        "added_memories": added_memories,
        "default_template_id": first_template_id,
    }
