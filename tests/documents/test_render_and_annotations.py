from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from folio.api import create_app
from folio.config import Settings
from folio.documents.annotations import export_annotated_copy
from folio.documents.pdf_edit import edit_pdf
from folio.documents.render import render_available, render_document_pages
from folio.errors import NotFoundError
from folio.store import Store
from folio.tools import DocumentTools
from folio.tools.models import AnnotationInput


def _sample_pdf(pages: int = 2) -> bytes:
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for idx in range(1, pages + 1):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td (Page {idx} sample text) Tj ET".encode())
        page.replace_contents(stream.flate_encode())
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_export_annotated_copy_across_pdf_docx_xlsx_and_edit_pdf(tmp_path):
    # 1. PDF annotations + page deletion
    pdf_src = tmp_path / "in.pdf"
    pdf_src.write_bytes(_sample_pdf(2))
    pdf_out = tmp_path / "annotated.pdf"
    ops = export_annotated_copy(
        pdf_src,
        pdf_out,
        [
            {"address": "page:2", "content": "核对第二页金额", "author": "高焱", "free_text": True},
        ],
    )
    assert len(ops) == 1
    assert PdfReader(pdf_out).pages[1].get("/Annots")

    pdf_trimmed = tmp_path / "trimmed.pdf"
    edit_ops, count = edit_pdf(pdf_src, pdf_trimmed, delete_pages=[2])
    assert count == 1 and "删除第 2 页" in edit_ops[0]
    assert len(PdfReader(pdf_trimmed).pages) == 1

    # 2. Word native comments
    docx_src = tmp_path / "in.docx"
    docx_out = tmp_path / "annotated.docx"
    doc = Document()
    doc.add_paragraph("第一段内容")
    doc.save(docx_src)
    docx_ops = export_annotated_copy(
        docx_src, docx_out, [{"address": "paragraph:0", "content": "补充日期", "author": "Folio"}]
    )
    assert len(docx_ops) == 1
    assert len(Document(docx_out).comments) == 1

    # 3. Excel native comments + formula preservation
    xlsx_src = tmp_path / "in.xlsx"
    xlsx_out = tmp_path / "annotated.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Sheet1"
    sheet["A1"] = 100
    sheet["A2"] = "=A1*2"
    book.save(xlsx_src)
    book.close()
    xlsx_ops = export_annotated_copy(
        xlsx_src, xlsx_out, [{"address": "Sheet1!A1", "content": "确认基数", "author": "Folio"}]
    )
    assert len(xlsx_ops) == 1
    out_book = load_workbook(xlsx_out)
    assert out_book["Sheet1"]["A1"].comment is not None
    assert "确认基数" in out_book["Sheet1"]["A1"].comment.text
    assert out_book["Sheet1"]["A2"].value == "=A1*2"
    out_book.close()


def test_annotations_api_workspace_isolation_render_and_tool(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        ws_a = client.post("/api/workspaces", json={"name": "A"}).json()["id"]
        ws_b = client.post("/api/workspaces", json={"name": "B"}).json()["id"]
        base_a = f"/api/workspaces/{ws_a}"
        base_b = f"/api/workspaces/{ws_b}"
        uploaded = client.post(
            base_a + "/documents",
            files={"file": ("report.pdf", _sample_pdf(2))},
        ).json()
        doc_id = uploaded["id"]

        # Create, list, update, export
        created = client.post(
            base_a + "/annotations",
            json={
                "target_kind": "document",
                "target_id": doc_id,
                "address": "page:1",
                "content": "请核对封面标题",
                "color": "blue",
            },
        )
        assert created.status_code == 201
        ann_id = created.json()["id"]

        # Workspace isolation
        with pytest.raises(NotFoundError):
            app.state.store.annotations(ws_b, "document", doc_id)
        resp_b = client.get(
            base_b + f"/annotations?target_kind=document&target_id={doc_id}"
        )
        assert resp_b.status_code == 404

        patched = client.patch(
            f"{base_a}/annotations/{ann_id}", json={"status": "resolved"}
        )
        assert patched.status_code == 200
        assert patched.json()["status"] == "resolved"

        exported = client.post(
            base_a + "/annotations/export",
            json={"target_kind": "document", "target_id": doc_id},
        )
        assert exported.status_code == 201
        dl = client.get(exported.json()["download_url"])
        assert dl.status_code == 200
        assert len(dl.content) > 0

        if render_available()["pdf"]:
            rendered = client.get(f"{base_a}/documents/{doc_id}/render").json()
            assert rendered["supported"] is True
            assert rendered["page_count"] == 2
            img = client.get(rendered["pages"][0]["url"])
            assert img.status_code == 200
            assert img.headers["content-type"] == "image/png"
            assert render_document_pages(
                Path(app.state.store.document(ws_a, doc_id, with_blocks=False)["path"]),
                tmp_path / "cache",
            )

        # Agent tool annotate_document
        task_id = app.state.store.create_task(ws_a, "添加批注", None)["id"]
        tools = DocumentTools(app.state.store, ws_a, task_id)
        tool_res = tools.annotate(
            doc_id,
            [AnnotationInput(address="page:2", content="第二页待确认", color="amber")],
        )
        assert tool_res["annotation_count"] == 1
        assert "artifact_id" in tool_res
        assert Store(tmp_path).artifact(ws_a, tool_res["artifact_id"])["name"].endswith(".pdf")
