import struct
import zlib
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls
from openpyxl import Workbook
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from folio.documents import form_structure
from folio.documents.delivery import inspect_delivery
from folio.documents.docx_edit import edit_docx
from folio.documents.docx_media import embed_images_in_docx, verify_embedded_images
from folio.documents.pdf_edit import edit_pdf
from folio.documents.render import render_available
from folio.errors import NotFoundError
from folio.store import Store
from folio.tools import DocumentTools, ImageEmbed, Patch
from folio.tools.models import Citation


def _minimal_png() -> bytes:
    """Create a valid 2x2 RGBA PNG without Pillow."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + b"\x1e\x64\xc8\xff" * 2 for _ in range(2))
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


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


def _docx_bytes(builder) -> bytes:
    doc = Document()
    builder(doc)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _xlsx_bytes() -> bytes:
    book = Workbook()
    ws = book.active
    ws.title = "Sheet1"
    ws["A1"] = "姓名"
    ws["B1"] = "{{姓名}}"
    buf = BytesIO()
    book.save(buf)
    book.close()
    return buf.getvalue()


def test_embed_images_in_docx_targets_and_hard_protections(tmp_path):
    png_path = tmp_path / "proof.png"
    png_path.write_bytes(_minimal_png())

    doc = Document()
    doc.add_paragraph("申请说明：")
    table = doc.add_table(rows=3, cols=2)
    # Mark row 0 as Word table header
    tbl_pr = table.rows[0]._tr.get_or_add_trPr()
    tbl_pr.append(OxmlElement("w:tblHeader"))
    table.rows[0].cells[0].text = "项目"
    table.rows[0].cells[1].text = "材料"
    table.rows[1].cells[0].text = "竞赛证书"
    table.rows[1].cells[1].text = "附图：{{截图}}"
    # Put a Word fldSimple field inside row 2 cell 1
    fld = parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="DATE"/>')
    table.rows[2].cells[1].paragraphs[0]._p.append(fld)

    # Hard protection: header cell rejected
    with pytest.raises(ValueError, match="表头"):
        embed_images_in_docx(
            doc, [{"image_path": png_path, "address": "table:0/row:0/cell:1"}]
        )

    # Hard protection: Word formula/field cell rejected
    with pytest.raises(ValueError, match="公式或域"):
        embed_images_in_docx(
            doc, [{"image_path": png_path, "address": "table:0/row:2/cell:1"}]
        )

    # Missing placeholder rejected
    with pytest.raises(ValueError, match="占位标记"):
        embed_images_in_docx(
            doc,
            [
                {
                    "image_path": png_path,
                    "address": "table:0/row:1/cell:1",
                    "replace_placeholder": "{{不存在}}",
                }
            ],
        )

    ops = embed_images_in_docx(
        doc,
        [
            {"image_path": png_path, "address": "paragraph:0", "width_cm": 8.0},
            {
                "image_path": png_path,
                "address": "table:0/row:1/cell:1",
                "replace_placeholder": "{{截图}}",
                "caption": "图1 竞赛证书",
            },
            {
                "image_path": png_path,
                "address": None,
                "page_break_before": True,
                "caption": "附录页",
            },
        ],
    )
    assert len(ops) == 3

    out_path = tmp_path / "embedded.docx"
    doc.save(out_path)
    verify_embedded_images(out_path, 3)

    saved = Document(out_path)
    assert len(saved.inline_shapes) == 3
    assert "{{截图}}" not in saved.tables[0].rows[1].cells[1].text
    assert "图1 竞赛证书" in saved.tables[0].rows[1].cells[1].text
    # The appended image paragraph has page_break_before=True
    assert any(p.paragraph_format.page_break_before for p in saved.paragraphs)


def test_pdf_structure_and_edit_pdf_keep_merge(tmp_path):
    pdf_a = tmp_path / "a.pdf"
    pdf_a.write_bytes(_sample_pdf(["Page One", "", "Page Three"]))
    pdf_b = tmp_path / "b.pdf"
    pdf_b.write_bytes(_sample_pdf(["Extra B1", "Extra B2"]))

    struct_info = form_structure(pdf_a)
    assert struct_info["page_count"] == 3
    assert struct_info["truncated"] is False
    assert [p["has_text"] for p in struct_info["pages"]] == [True, False, True]

    # Mutual exclusion
    with pytest.raises(ValueError, match="不能同时指定"):
        edit_pdf(pdf_a, tmp_path / "bad.pdf", delete_pages=[2], keep_pages=[1, 3])

    # Extract + reorder + merge
    out = tmp_path / "assembled.pdf"
    ops, count = edit_pdf(
        pdf_a,
        out,
        keep_pages=[3, 1],
        merge_paths=[(pdf_b, "b.pdf")],
    )
    assert count == 2
    assert any("提取/重排" in op for op in ops)
    assert any("合并" in op for op in ops)

    reader = PdfReader(out)
    assert len(reader.pages) == 4
    assert "Page Three" in (reader.pages[0].extract_text() or "")
    assert "Page One" in (reader.pages[1].extract_text() or "")
    assert "Extra B1" in (reader.pages[2].extract_text() or "")


def test_edit_docx_delete_paragraphs_and_embed_images(tmp_path):
    png_path = tmp_path / "img.png"
    png_path.write_bytes(_minimal_png())

    src = tmp_path / "src.docx"
    src.write_bytes(
        _docx_bytes(
            lambda d: [
                d.add_paragraph("标题"),
                d.add_paragraph("待删除草稿段落"),
                d.add_paragraph("正文保留"),
            ]
        )
    )

    with pytest.raises(ValueError, match="不能删除文档的全部段落"):
        edit_docx(src, tmp_path / "nope.docx", [], delete_paragraphs=[0, 1, 2])

    with pytest.raises(ValueError, match="不能在待删除的段落上插入截图"):
        edit_docx(
            src,
            tmp_path / "nope2.docx",
            [],
            delete_paragraphs=[1],
            images=[{"image_path": png_path, "address": "paragraph:1"}],
        )

    out = tmp_path / "edited.docx"
    ops, _ = edit_docx(
        src,
        out,
        [],
        delete_paragraphs=[1],
        images=[{"image_path": png_path, "address": "paragraph:2", "caption": "附图"}],
    )
    assert any("删除第 2 段" in op for op in ops)
    assert any("插入截图" in op for op in ops)

    edited = Document(out)
    texts = [p.text for p in edited.paragraphs]
    assert not any("待删除草稿段落" in t for t in texts)
    assert any("正文保留" in t for t in texts)
    assert len(edited.inline_shapes) == 1


@pytest.mark.skipif(not render_available()["pdf"], reason="pdftoppm not available")
def test_tools_fill_and_edit_media_pdf_end_to_end(tmp_path):
    store = Store(tmp_path)
    ws_a = store.create_workspace("A")["id"]
    ws_b = store.create_workspace("B")["id"]
    task_id = store.create_task(ws_a, "填表并插图", None)["id"]

    # Build DOCX template
    def build_tpl(doc):
        doc.add_paragraph("申请人：{{姓名}}")
        tbl = doc.add_table(rows=2, cols=2)
        tbl.rows[0].cells[0].text = "奖项名称"
        tbl.rows[0].cells[1].text = "证明截图"
        tbl.rows[1].cells[0].text = "蓝桥杯省一等奖"
        tbl.rows[1].cells[1].text = "{{附件截图}}"

    tpl_doc = store.add_document(ws_a, "综测申请表.docx", "template", _docx_bytes(build_tpl))
    pdf_doc = store.add_document(
        ws_a, "奖项证明.pdf", "source", _sample_pdf(["Award Page 1", "Patent Page 2"])
    )
    extra_pdf = store.add_document(ws_a, "补充证明.pdf", "source", _sample_pdf(["Supplement 1"]))
    note_doc = store.add_document(ws_a, "个人资料.txt", "source", "姓名：高焱".encode("utf-8"))
    xlsx_doc = store.add_document(ws_a, "空表.xlsx", "template", _xlsx_bytes())
    other_ws_pdf = store.add_document(ws_b, "他域.pdf", "source", _sample_pdf(["Other"]))

    tools = DocumentTools(store, ws_a, task_id)

    # Read PDF structure via tool
    pdf_read = tools.read(pdf_doc["id"], include_structure=True)
    assert pdf_read["structure"]["page_count"] == 2

    # Self-reference image rejected
    with pytest.raises(ValueError, match="自身"):
        tools.fill(
            tpl_doc["id"],
            images=[ImageEmbed(source_document_id=tpl_doc["id"], page=1)],
        )

    # Cross-workspace image rejected
    with pytest.raises(NotFoundError):
        tools.fill(
            tpl_doc["id"],
            images=[ImageEmbed(source_document_id=other_ws_pdf["id"], page=1)],
        )

    # XLSX image target succeeds on data cells and rejects protected header row
    with pytest.raises(ValueError, match="表头行"):
        tools.fill(
            xlsx_doc["id"],
            images=[ImageEmbed(source_document_id=pdf_doc["id"], page=1, address="Sheet1!A1")],
        )
    xlsx_img = tools.fill(
        xlsx_doc["id"],
        images=[ImageEmbed(source_document_id=pdf_doc["id"], page=1, address="Sheet1!C2")],
    )
    assert len(xlsx_img["report"]["embedded_images"]) == 1

    # End-to-end fill with text patch + PDF page 2 screenshot into table cell
    res = tools.fill(
        tpl_doc["id"],
        patches=[
            Patch(
                address="paragraph:0",
                value="高焱",
                placeholder="{{姓名}}",
                sources=[
                    Citation(
                        document_id=note_doc["id"],
                        address="line:0/offset:0",
                        quote="高焱",
                    )
                ],
            )
        ],
        images=[
            ImageEmbed(
                source_document_id=pdf_doc["id"],
                page=2,
                address="table:0/row:1/cell:1",
                replace_placeholder="{{附件截图}}",
                caption="专利受理通知书（第2页）",
            )
        ],
    )
    report = res["report"]
    assert report["remaining_placeholder_count"] == 0
    assert len(report["embedded_images"]) == 1
    assert report["embedded_images"][0]["page"] == 2

    out_docx_path = Path(store.artifact(ws_a, res["artifact_id"])["path"])
    tpl_path = Path(store.document(ws_a, tpl_doc["id"], with_blocks=False)["path"])
    assert inspect_delivery(out_docx_path, report, original=tpl_path)[
        "remaining_placeholder_count"
    ] == 0
    out_docx = Document(out_docx_path)
    assert len(out_docx.inline_shapes) == 1
    assert "{{附件截图}}" not in out_docx.tables[0].rows[1].cells[1].text

    # Image-only continuation using base_artifact_id
    cont = tools.fill(
        tpl_doc["id"],
        base_artifact_id=res["artifact_id"],
        images=[
            ImageEmbed(
                source_document_id=pdf_doc["id"],
                page=1,
                page_break_before=True,
                caption="竞赛证书（第1页）",
            )
        ],
    )
    assert len(cont["report"]["embedded_images"]) == 2
    cont_docx = Document(store.artifact(ws_a, cont["artifact_id"])["path"])
    assert len(cont_docx.inline_shapes) == 2

    # End-to-end PDF keep_pages + merge_document_ids via tools.edit
    merged = tools.edit(
        pdf_doc["id"],
        keep_pages=[2],
        merge_document_ids=[extra_pdf["id"]],
    )
    merged_pdf = PdfReader(store.artifact(ws_a, merged["artifact_id"])["path"])
    assert len(merged_pdf.pages) == 2
    assert "Patent Page 2" in (merged_pdf.pages[0].extract_text() or "")
    assert "Supplement 1" in (merged_pdf.pages[1].extract_text() or "")
