from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document
from docx.oxml import OxmlElement
from openpyxl import Workbook, load_workbook
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

from folio.documents import form_structure, parse
from folio.documents.docx_advanced import (
    apply_track_changes,
    clone_table_rows,
    delete_table_rows,
    toggle_checkboxes,
)
from folio.documents.image_read import image_to_pdf_bytes
from folio.documents.render import render_available
from folio.store import Store
from folio.tools import DocumentTools, ImageEmbed, RowBatch, SummaryRow
from folio.tools.models import (
    CheckboxToggle,
    Citation,
    NumberFormatRule,
    SheetCopy,
    SheetRowDelete,
    TableRow,
    TableRowClone,
    TableRowDelete,
    TrackChange,
)


def _png_bytes(color=(30, 100, 200), size=(24, 18)) -> bytes:
    buf = BytesIO()
    img = Image.new("RGBA", size, (*color, 255))
    img.save(buf, format="PNG")
    return buf.getvalue()


def _jpg_bytes(color=(180, 60, 40), size=(20, 16)) -> bytes:
    buf = BytesIO()
    img = Image.new("RGB", size, color)
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _docx_bytes(builder) -> bytes:
    doc = Document()
    builder(doc)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _xlsx_bytes(builder) -> bytes:
    book = Workbook()
    builder(book)
    buf = BytesIO()
    book.save(buf)
    book.close()
    return buf.getvalue()


def _sample_pdf(page_texts: list[str]) -> bytes:
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for text in page_texts:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())
            page.replace_contents(stream.flate_encode())
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _acroform_pdf() -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    widget = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/FT"): NameObject("/Tx"),
            NameObject("/T"): TextStringObject("applicant_name"),
            NameObject("/V"): TextStringObject(""),
            NameObject("/Rect"): ArrayObject(
                [NumberObject(72), NumberObject(700), NumberObject(250), NumberObject(724)]
            ),
            NameObject("/P"): page.indirect_reference,
        }
    )
    w_ref = writer._add_object(widget)
    page[NameObject("/Annots")] = ArrayObject([w_ref])
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {NameObject("/Fields"): ArrayObject([w_ref])}
    )
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_tool_cap_remains_ten(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Cap")["id"]
    task_id = store.create_task(ws, "Check tools", None)["id"]
    tools = DocumentTools(store, ws, task_id).as_tools()
    assert len(tools) == 10


def test_image_upload_parsing_embedding_and_pdf_conversion(tmp_path):
    png_path = tmp_path / "award.png"
    png_path.write_bytes(_png_bytes())
    jpg_path = tmp_path / "receipt.jpg"
    jpg_path.write_bytes(_jpg_bytes())

    blocks = parse(png_path)
    assert len(blocks) == 1
    assert "PNG 24x18" in blocks[0]["text"]
    assert form_structure(jpg_path) == {
        "width": 20,
        "height": 16,
        "format": "JPEG",
        "mode": "RGB",
    }

    pdf_reader = PdfReader(BytesIO(image_to_pdf_bytes(png_path)))
    assert len(pdf_reader.pages) == 1

    store = Store(tmp_path)
    ws = store.create_workspace("Img")["id"]
    task_id = store.create_task(ws, "图片嵌入测试", None)["id"]
    png_doc = store.add_document(ws, "奖状.png", "source", _png_bytes())
    jpg_doc = store.add_document(ws, "发票.jpg", "source", _jpg_bytes())
    docx_doc = store.add_document(
        ws, "申请表.docx", "template", _docx_bytes(lambda d: d.add_paragraph("附件："))
    )
    xlsx_doc = store.add_document(
        ws,
        "报销表.xlsx",
        "template",
        _xlsx_bytes(lambda b: b.active.append(["项目", "金额", "凭证"])),
    )
    tools = DocumentTools(store, ws, task_id)

    info = tools.read(png_doc["id"], include_structure=True)
    assert info["structure"]["width"] == 24

    res_docx = tools.fill(
        docx_doc["id"],
        images=[ImageEmbed(source_document_id=png_doc["id"], address="paragraph:0", caption="图1")],
    )
    assert len(Document(store.artifact(ws, res_docx["artifact_id"])["path"]).inline_shapes) == 1

    res_xlsx = tools.fill(
        xlsx_doc["id"],
        images=[ImageEmbed(source_document_id=jpg_doc["id"], address="Sheet!C2")],
    )
    wb = load_workbook(store.artifact(ws, res_xlsx["artifact_id"])["path"])
    assert len(wb["Sheet"]._images) == 1
    wb.close()

    # Convert uploaded image to PDF and merge another PDF
    extra_pdf = store.add_document(ws, "说明.pdf", "source", _sample_pdf(["Doc Page"]))
    pdf_from_img = tools.edit(
        png_doc["id"], export_pdf=True, merge_document_ids=[extra_pdf["id"]]
    )
    merged = PdfReader(store.artifact(ws, pdf_from_img["artifact_id"])["path"])
    assert len(merged.pages) == 2


@pytest.mark.skipif(not render_available()["office"], reason="soffice not available")
def test_office_to_pdf_and_multiformat_assembly(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Assemble")["id"]
    task_id = store.create_task(ws, "导出合并PDF", None)["id"]

    docx_doc = store.add_document(
        ws,
        "申报表.docx",
        "source",
        _docx_bytes(lambda d: [d.add_paragraph("主申请表"), d.add_paragraph("姓名：高焱")]),
    )
    pdf_doc = store.add_document(ws, "附件.pdf", "source", _sample_pdf(["Cert Page 1"]))
    png_doc = store.add_document(ws, "照片.png", "source", _png_bytes())

    tools = DocumentTools(store, ws, task_id)
    out = tools.edit(
        docx_doc["id"],
        old="高焱",
        new="高焱（已核验）",
        export_pdf=True,
        merge_document_ids=[pdf_doc["id"], png_doc["id"]],
    )
    out_path = Path(store.artifact(ws, out["artifact_id"])["path"])
    assert out_path.suffix == ".pdf"
    reader = PdfReader(out_path)
    assert len(reader.pages) == 3


def test_word_merged_table_rows_checkboxes_track_changes_and_rich_builder(tmp_path):
    # 1. Merged-header Word table: structure detection + batch row expansion + row clone/delete
    def build_merged(doc):
        t = doc.add_table(rows=3, cols=3)
        t.rows[0].cells[0].merge(t.rows[0].cells[2])
        t.rows[0].cells[0].text = "获奖明细表"
        t.rows[1].cells[0].text = "奖项"
        t.rows[1].cells[1].text = "等级"
        t.rows[1].cells[2].text = "日期"
        t._tbl.tr_lst[1].get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        doc.add_paragraph("申报级别：☐国家级  ☐省级  ☐校级")
        doc.add_paragraph("本人承诺以上材料真实有效。")

    store = Store(tmp_path)
    ws = store.create_workspace("WordAdv")["id"]
    task_id = store.create_task(ws, "Word高级功能", None)["id"]
    doc_rec = store.add_document(ws, "复杂表.docx", "template", _docx_bytes(build_merged))
    src_rec = store.add_document(
        ws, "依据.txt", "source", "蓝桥杯 | 省级一等奖 | 2026-05-18".encode("utf-8")
    )
    tools = DocumentTools(store, ws, task_id)

    # Verify merged-header structure reports header_row=1, next_row=2
    info = tools.read(doc_rec["id"], include_structure=True)
    tbl_meta = info["structure"]["tables"][0]
    assert tbl_meta["header_row"] == 1
    assert tbl_meta["next_row"] == 2
    assert tbl_meta["regular_grid"] is False

    # Batch fill 2 rows into the merged-header table (expands beyond initial 3 rows)
    cite = Citation(
        document_id=src_rec["id"],
        address="line:0/offset:0",
        quote="蓝桥杯 | 省级一等奖 | 2026-05-18",
    )
    filled = tools.fill(
        doc_rec["id"],
        batches=[
            RowBatch(
                table=0,
                header_row=1,
                start_row=2,
                headers=["奖项", "等级", "日期"],
                rows=[
                    TableRow(values=["蓝桥杯", "省级一等奖", "2026-05-18"], sources=[cite]),
                    TableRow(values=["蓝桥杯", "省级一等奖", "2026-05-18"], sources=[cite]),
                ],
            )
        ],
    )
    filled_doc = Document(store.artifact(ws, filled["artifact_id"])["path"])
    assert len(filled_doc.tables[0].rows) == 4
    assert filled_doc.tables[0].rows[3].cells[0].text == "蓝桥杯"

    # Reject deleting header row
    with pytest.raises(ValueError, match="表头"):
        delete_table_rows(filled_doc, 0, [1])
    # Clone row 2 and delete row 3 directly on filled_doc
    clone_table_rows(filled_doc, 0, 2, 1)
    assert len(filled_doc.tables[0].rows) == 5
    delete_table_rows(filled_doc, 0, [4])
    assert len(filled_doc.tables[0].rows) == 4

    # Direct unit test for toggle_checkboxes and apply_track_changes
    toggle_checkboxes(
        filled_doc, [{"address": "paragraph:0", "checked": True, "option_text": "省级"}]
    )
    assert "☐国家级  ☑省级  ☐校级" in filled_doc.paragraphs[0].text

    apply_track_changes(
        filled_doc, [{"address": "paragraph:1", "old": "真实有效", "new": "真实准确且完整"}]
    )
    assert filled_doc.element.xpath(".//w:del")
    assert filled_doc.element.xpath(".//w:ins")

    # End-to-end tools.edit combining clone_rows, delete_table_rows, checkboxes, and track_changes
    edited = tools.edit(
        doc_rec["id"],
        clone_rows=[TableRowClone(table=0, template_row=2, count=2)],
        checkboxes=[CheckboxToggle(address="paragraph:0", checked=True, option_text="国家级")],
        track_changes=[TrackChange(address="paragraph:1", old="真实有效", new="真实准确")],
    )
    edited_doc = Document(store.artifact(ws, edited["artifact_id"])["path"])
    assert len(edited_doc.tables[0].rows) == 5
    assert "☑国家级" in edited_doc.paragraphs[0].text
    assert edited_doc.element.xpath(".//w:del")
    assert edited_doc.element.xpath(".//w:ins")

    # Continue deleting one cloned row using base_artifact_id
    trimmed = tools.edit(
        doc_rec["id"],
        base_artifact_id=edited["artifact_id"],
        delete_table_rows=[TableRowDelete(table=0, rows=[4])],
    )
    assert len(Document(store.artifact(ws, trimmed["artifact_id"])["path"]).tables[0].rows) == 4

    # Rich multi-section Word document builder via generate_table(format="docx", sections=...)
    png_doc = store.add_document(ws, "配图.png", "source", _png_bytes())
    rich = tools.create_table(
        "成果汇总结算报告",
        format="docx",
        header_text="工作台生成报告",
        footer_text="内部材料",
        page_numbers=True,
        sections=[
            {"heading": "一、基本情况", "level": 1, "paragraphs": ["本报告汇总阶段成果。"]},
            {
                "heading": "二、明细表",
                "level": 2,
                "table": {"columns": ["名称", "类别"], "rows": [["项目A", "竞赛"]]},
            },
        ],
        images=[ImageEmbed(source_document_id=png_doc["id"], caption="附图")],
    )
    rich_doc = Document(store.artifact(ws, rich["artifact_id"])["path"])
    assert len(rich_doc.tables) == 1
    assert len(rich_doc.inline_shapes) == 1
    assert any(p._element.xpath(".//w:fldSimple") for p in rich_doc.sections[0].footer.paragraphs)


def test_pdf_rotation_and_acroform_filling(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("PDFAdv")["id"]
    task_id = store.create_task(ws, "PDF高级操作", None)["id"]

    pdf_doc = store.add_document(ws, "扫描件.pdf", "source", _sample_pdf(["P1", "P2"]))
    form_doc = store.add_document(ws, "空表单.pdf", "source", _acroform_pdf())
    tools = DocumentTools(store, ws, task_id)

    # Rotate page 2 by 90 degrees
    rotated = tools.edit(pdf_doc["id"], rotate_pages={2: 90})
    r_reader = PdfReader(store.artifact(ws, rotated["artifact_id"])["path"])
    assert r_reader.pages[1].get("/Rotate") == 90
    assert r_reader.pages[0].get("/Rotate") in (None, 0)

    # AcroForm structure inspection + field filling
    struct_res = tools.read(form_doc["id"], include_structure=True)
    fields = struct_res["structure"]["form_fields"]
    assert len(fields) == 1 and fields[0]["name"] == "applicant_name"

    filled = tools.edit(form_doc["id"], form_values={"applicant_name": "高焱"})
    f_reader = PdfReader(store.artifact(ws, filled["artifact_id"])["path"])
    assert str(f_reader.get_fields()["applicant_name"]["/V"]) == "高焱"


def test_excel_edit_protections_and_dynamic_summary_formulas(tmp_path):
    def build_wb(book):
        ws = book.active
        ws.title = "明细"
        ws.append(["项目", "金额", "合计公式"])
        ws.append(["差旅费", 200, "=B2"])
        ws.append(["多余空白范例", 0, None])
        ws.append(["总计", "=SUM(B2:B2)", None])

    store = Store(tmp_path)
    ws = store.create_workspace("XlsxAdv")["id"]
    task_id = store.create_task(ws, "Excel高级操作", None)["id"]
    wb_doc = store.add_document(ws, "台账.xlsx", "source", _xlsx_bytes(build_wb))
    png_doc = store.add_document(ws, "凭证.png", "source", _png_bytes())
    src_doc = store.add_document(ws, "记录.txt", "source", "条目甲 100\n条目乙 250".encode("utf-8"))
    tools = DocumentTools(store, ws, task_id)

    # Reject deleting header row or formula row
    with pytest.raises(ValueError, match="表头"):
        tools.edit(wb_doc["id"], delete_rows=[SheetRowDelete(sheet="明细", rows=[1])])
    with pytest.raises(ValueError, match="公式"):
        tools.edit(wb_doc["id"], delete_rows=[SheetRowDelete(sheet="明细", rows=[2])])

    # Safe edits: copy/rename sheet, delete row 3, currency format, freeze, autofit, image
    edited = tools.edit(
        wb_doc["id"],
        copy_sheets=[SheetCopy(source="明细", target="备份")],
        rename_sheets={"明细": "正式明细"},
        delete_rows=[SheetRowDelete(sheet="正式明细", rows=[3])],
        number_formats=[NumberFormatRule(address="正式明细!B2:B3", format="¥#,##0.00")],
        freeze_panes={"正式明细": "A2"},
        auto_fit=True,
        images=[ImageEmbed(source_document_id=png_doc["id"], address="正式明细!D2")],
    )
    out_wb = load_workbook(store.artifact(ws, edited["artifact_id"])["path"])
    assert "正式明细" in out_wb.sheetnames and "备份" in out_wb.sheetnames
    assert out_wb["正式明细"].max_row == 3
    assert out_wb["正式明细"]["B2"].number_format == "¥#,##0.00"
    assert out_wb["正式明细"].freeze_panes == "A2"
    assert len(out_wb["正式明细"]._images) == 1
    out_wb.close()

    # Dynamic summary_formulas in generate_table
    tbl = tools.create_table(
        "费用汇总",
        columns=["项目", "金额"],
        rows=[
            SummaryRow(
                values=["条目甲", 100],
                sources=[
                    Citation(
                        document_id=src_doc["id"],
                        address="line:0/offset:0",
                        quote="条目甲 100",
                    )
                ],
            ),
            SummaryRow(
                values=["条目乙", 250],
                sources=[
                    Citation(
                        document_id=src_doc["id"],
                        address="line:1/offset:0",
                        quote="条目乙 250",
                    )
                ],
            ),
        ],
        summary_formulas={1: "SUM"},
    )
    tbl_wb = load_workbook(store.artifact(ws, tbl["artifact_id"])["path"])
    sheet = tbl_wb["汇总表"]
    assert sheet["A5"].value == "合计"
    assert sheet["B5"].value == "=SUM(B3:B4)"
    tbl_wb.close()


def test_structured_diff_and_multimodal_vision_reading(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("DiffVision")["id"]
    task_id = store.create_task(ws, "对比与视觉", None)["id"]

    doc_v1 = store.add_document(
        ws,
        "v1.docx",
        "source",
        _docx_bytes(lambda d: [d.add_paragraph("标题"), d.add_paragraph("金额：100")]),
    )
    doc_v2 = store.add_document(
        ws,
        "v2.docx",
        "source",
        _docx_bytes(
            lambda d: [
                d.add_paragraph("标题"),
                d.add_paragraph("金额：200"),
                d.add_paragraph("新增备注"),
            ]
        ),
    )
    png_doc = store.add_document(ws, "奖状.png", "source", _png_bytes())
    pdf_doc = store.add_document(ws, "扫描.pdf", "source", _sample_pdf(["Scanned Look"]))

    captured = []

    class StubVisionModel:
        def invoke(self, messages):
            captured.append(messages[0].content)
            return SimpleNamespace(text="识别结果：一等奖证书，编号202601")

    tools = DocumentTools(store, ws, task_id, vision_model=StubVisionModel())

    diff_res = tools.read(doc_v1["id"], compare_to_id=doc_v2["id"])
    assert diff_res["diff"]["summary"]["identical"] is False
    assert diff_res["diff"]["summary"]["changed"] == 1
    assert diff_res["diff"]["summary"]["added"] == 1
    assert diff_res["diff"]["changed"][0]["before"] == "金额：100"
    assert diff_res["diff"]["changed"][0]["after"] == "金额：200"

    vis_png = tools.read(png_doc["id"], vision=True, vision_prompt="读取证书编号")
    assert "一等奖证书" in vis_png["vision"]["vision_text"]
    assert captured[-1][1]["image_url"]["url"].startswith("data:image/png;base64,")

    if render_available()["pdf"]:
        vis_pdf = tools.read(pdf_doc["id"], vision=True, vision_page=1)
        assert vis_pdf["vision"]["page"] == 1
        assert captured[-1][1]["image_url"]["url"].startswith("data:image/png;base64,")
