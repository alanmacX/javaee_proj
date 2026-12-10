from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from folio import documents
from folio.api import create_app
from folio.config import Settings
from folio.documents import pdf_read
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch


def _pdf(*pages: bytes) -> bytes:
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            stream = DecodedStreamObject()
            stream.set_data(b"BT /F1 12 Tf 72 720 Td (" + text + b") Tj ET")
            page.replace_contents(stream.flate_encode())
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_upload_search_cite_and_preview(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    content = _pdf(b"Inventory summary", b"", b"Unit price: 24")
    with TestClient(app) as client:
        workspace = client.post("/api/workspaces", json={"name": "test"}).json()["id"]
        base = f"/api/workspaces/{workspace}/documents"
        upload = client.post(base, files={"file": ("价格表.PDF", content)})
        assert upload.status_code == 201, upload.text
        doc = upload.json()
        assert (doc["role"], doc["doc_type"], doc["block_count"]) == ("source", "PDF 文档", 2)

        url = f"{base}/{doc['id']}"
        address = "page:3/block:0"
        read = client.get(url, params={"address": address, "limit": 1}).json()
        assert read["offset"] == 1
        assert read["blocks"] == [{"address": address, "text": "Unit price: 24"}]

        store = app.state.store
        hits = store.search_sources(workspace, ["unit price"], limit=5)
        assert [(hit["document_id"], hit["address"], hit["offset"]) for hit in hits] == [
            (doc["id"], address, 1)
        ]
        tools = DocumentTools(store, workspace, "")
        citation = Citation(document_id=doc["id"], address=address, quote="Unit price: 24")
        tools.cite([citation])
        with pytest.raises(ValueError, match="原文不匹配"):
            tools.cite([citation.model_copy(update={"quote": "Unit price: 25"})])
        with pytest.raises(ValueError, match="仅支持"):
            tools.fill(doc["id"], [Patch(address=address, value=25, sources=[citation])])

        download = client.get(url + "/download")
        assert download.content == content
        assert download.headers["content-disposition"].startswith("attachment;")
        preview = client.get(url + "/download?inline=true", headers={"Range": "bytes=0-7"})
        assert preview.status_code == 206
        assert preview.content == content[:8]
        assert preview.headers["content-type"] == "application/pdf"
        assert preview.headers["content-disposition"].startswith("inline;")


@pytest.mark.parametrize("suffix", [".pdf", ".txt", ".md"])
def test_template_upload_rejects_source_only_formats(tmp_path, suffix):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        workspace = client.post("/api/workspaces", json={"name": "test"}).json()["id"]
        response = client.post(
            f"/api/workspaces/{workspace}/documents",
            data={"role": "template"},
            files={"file": ("form" + suffix, _pdf(b"Source") if suffix == ".pdf" else b"Text")},
        )
        assert response.status_code == 422
        assert "待填表格仅支持 .docx、.xlsx" in response.json()["detail"]
        assert app.state.store.documents(workspace) == []


@pytest.mark.parametrize(
    ("module", "attribute", "limit", "error"),
    [
        (pdf_read, "MAX_PDF_PAGES", 1, "页数超过"),
        (documents, "MAX_TEXT", 9, "字数超出"),
    ],
)
def test_pdf_limits_leave_no_document_or_original(
    tmp_path, monkeypatch, module, attribute, limit, error
):
    monkeypatch.setattr(module, attribute, limit)
    store = Store(tmp_path)
    workspace = store.create_workspace("test")["id"]
    with pytest.raises(ValueError, match=error):
        store.add_document(workspace, "report.pdf", "source", _pdf(b"First", b"Second"))
    assert store.documents(workspace) == []
    assert not list((tmp_path / workspace / "documents").iterdir())


def test_pdf_page_limit_error_skips_bad_page_and_keeps_document(tmp_path, monkeypatch):
    from pypdf import PageObject
    from pypdf.errors import LimitReachedError

    original_extract = PageObject.extract_text
    calls = {"n": 0}

    def flaky_extract(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise LimitReachedError("complex page stream")
        return original_extract(self, *args, **kwargs)

    monkeypatch.setattr(PageObject, "extract_text", flaky_extract)
    store = Store(tmp_path)
    workspace = store.create_workspace("test")["id"]
    doc = store.add_document(workspace, "mixed.pdf", "source", _pdf(b"Complex", b"Page two text"))
    saved = store.document(workspace, doc["id"])
    assert [b["address"] for b in saved["blocks"]] == ["page:2/block:0"]
    assert saved["blocks"][0]["text"] == "Page two text"
