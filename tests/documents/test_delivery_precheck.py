import io
import json

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from pypdf import PdfWriter

from folio.api import create_app
from folio.config import Settings
from folio.documents.delivery import MAX_PLACEHOLDER_DETAILS, inspect_delivery
from folio.tools import Citation, DocumentTools, Patch


def citation(quote):
    return Citation(document_id="task_input", address="request", quote=quote)


@pytest.fixture
def app_workspace(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Delivery")["id"]
        conversation = store.create_conversation(ws, "Forms")["id"]
        task = store.create_task(ws, "Name Alice", None, conversation)["id"]
        yield client, store, ws, conversation, DocumentTools(store, ws, task)


def test_delivery_reads_actual_output_and_saved_version_not_model_missing_list(app_workspace):
    client, store, ws, conversation, ops = app_workspace
    book = Workbook()
    sheet = book.active
    sheet.append(["Name", "{{name}}"])
    sheet.append(["Phone", "{{phone}}"])
    sheet.append(["Optional", None])
    sheet.append(["Existing values", "-", "/", "无"])
    raw = io.BytesIO()
    book.save(raw)
    book.close()
    original = raw.getvalue()
    template = store.add_document(ws, "form.xlsx", "template", original)["id"]
    receipt = ops.fill(
        template,
        [Patch(address="Sheet!B1", value="Alice", sources=[citation("Alice")])],
        missing=[],
    )
    store.finish_task(ws, ops.task, "completed")
    base = f"/api/workspaces/{ws}"
    artifact = receipt["artifact_id"]
    task = client.get(f"{base}/tasks/{ops.task}").json()
    assert task["artifacts"][0]["report"]["missing"] == []
    assert task["artifacts"][0]["report"]["remaining_placeholder_count"] == 1
    history = client.get(f"{base}/conversations/{conversation}").json()
    assert history["tasks"][0]["artifacts"][0]["report"]["remaining_placeholder_count"] == 1
    check = client.get(f"{base}/artifacts/{artifact}/download-check").json()
    assert check["id"] == artifact and check["placeholder_count"] == 1
    assert [(item["address"], item["placeholder"]) for item in check["placeholders"]] == [
        ("Sheet!B2", "{{phone}}")
    ]
    old_bytes = client.get(check["download_url"]).content
    saved = client.post(
        f"{base}/artifacts/{artifact}/edit",
        json={
            "edits": [{"address": "Sheet!B2", "value": "001234"}],
        },
    )
    assert saved.status_code == 201, saved.text
    new_id = saved.json()["id"]
    final = client.get(f"{base}/artifacts/{new_id}/download-check").json()
    assert final["id"] == new_id and final["placeholders"] == []
    filled = load_workbook(io.BytesIO(client.get(final["download_url"]).content))
    assert filled.active["B1"].value == "Alice" and filled.active["B2"].value == "001234"
    assert filled.active["B3"].value is None and filled.active["B4"].value == "-"
    filled.close()
    assert client.get(check["download_url"]).content == old_bytes
    assert (
        client.get(f"{base}/artifacts/{artifact}/download-check").json()["placeholder_count"] == 1
    )
    assert client.get(f"{base}/documents/{template}/download").content == original
    foreign = store.create_workspace("Other")["id"]
    assert (
        client.get(f"/api/workspaces/{foreign}/artifacts/{new_id}/download-check").status_code
        == 404
    )


def test_unreported_word_paragraph_slots_get_an_editable_preview(app_workspace):
    client, store, ws, _, ops = app_workspace
    doc = Document()
    doc.add_paragraph("Name: {{name}} / Phone: {{phone}}")
    doc.sections[0].header.paragraphs[0].text = "Ref: {{reference}}"
    raw = io.BytesIO()
    doc.save(raw)
    template = store.add_document(ws, "form.docx", "template", raw.getvalue())["id"]
    artifact = ops.fill(
        template,
        [
            Patch(
                address="paragraph:0",
                value="Alice",
                placeholder="{{name}}",
                sources=[citation("Alice")],
            )
        ],
        missing=[],
    )["artifact_id"]
    base = f"/api/workspaces/{ws}/artifacts/{artifact}"
    preview = client.get(base).json()
    assert preview["report"]["remaining_placeholder_count"] == 2
    cells = {
        cell["address"]: cell
        for grid in preview["grids"]
        for row in grid["rows"]
        for cell in row["cells"]
    }
    assert cells["paragraph:0"]["editable"]
    assert any(
        slot["pending"] and slot["slot_index"] == 1 for slot in cells["paragraph:0"]["edit_slots"]
    )
    checked = client.get(base + "/download-check").json()
    phone = next(item for item in checked["placeholders"] if item["placeholder"] == "{{phone}}")
    assert phone["slot_index"] == 1
    assert any("header:" in item["address"] for item in checked["placeholders"])


@pytest.mark.parametrize("suffix", [".txt", ".md"])
def test_text_preflight_preserves_original_slot_positions(app_workspace, suffix):
    client, store, ws, _, ops = app_workspace
    source = store.add_document(
        ws, "form" + suffix, "source", b"Name: {{name}} / Phone: {{phone}}\nOptional:\n"
    )["id"]
    artifact = ops.fill(
        source,
        [Patch(address="line:0/offset:0/slot:0", value="Alice", sources=[citation("Alice")])],
        missing=[],
    )["artifact_id"]
    check = client.get(f"/api/workspaces/{ws}/artifacts/{artifact}/download-check").json()
    assert check["placeholder_count"] == 1
    assert check["placeholders"][0]["address"] == "line:0/offset:0/slot:1"
    assert check["report"]["template_id"] == source


def test_legacy_artifact_summary_is_backfilled_without_rewriting_evidence(app_workspace, tmp_path):
    client, store, ws, conversation, ops = app_workspace
    path = tmp_path / "legacy.txt"
    path.write_text("Name Alice\nPhone {{phone}}", encoding="utf-8")
    original_report = {
        "kind": "template_fill",
        "missing": [],
        "patches": [
            {
                "address": "line:0/offset:0",
                "value": "Alice",
                "sources": [citation("Alice").model_dump()],
            }
        ],
    }
    store.save_artifact(ws, ops.task, "legacy", path, original_report, "legacy.txt")
    store.finish_task(ws, ops.task, "completed")
    history = client.get(f"/api/workspaces/{ws}/conversations/{conversation}").json()
    summary = history["tasks"][0]["artifacts"][0]["report"]
    assert summary["remaining_placeholder_count"] == 1
    assert "patches" not in summary
    report = json.loads(store.artifact(ws, "legacy")["report"])
    assert report["patches"] == original_report["patches"]


def test_large_placeholder_list_keeps_truthful_total_and_plain_blanks_are_ignored(tmp_path):
    path = tmp_path / "many.txt"
    path.write_text("\n" * 4 + "{{value}}\n" * (MAX_PLACEHOLDER_DETAILS + 3), encoding="utf-8")
    report = inspect_delivery(path, {})
    assert report["remaining_placeholder_count"] == MAX_PLACEHOLDER_DETAILS + 3
    assert len(report["remaining_placeholders"]) == MAX_PLACEHOLDER_DETAILS
    assert report["remaining_placeholders_truncated"]


def test_literal_equals_text_is_scanned_but_formula_expressions_are_not(tmp_path):
    book = Workbook()
    book.active["A1"] = "={{name}}"
    book.active["A1"].data_type = "s"
    book.active["B1"] = '=IF(1,"{{formula text}}","")'
    path = tmp_path / "literal.xlsx"
    book.save(path)
    book.close()
    scan = inspect_delivery(path, {})
    assert scan["remaining_placeholder_count"] == 1
    assert scan["remaining_placeholders"][0]["address"] == "Sheet!A1"


def test_text_whole_line_missing_target_counts_its_remaining_slot_once(tmp_path):
    original, current = tmp_path / "original.txt", tmp_path / "current.txt"
    original.write_text("Name {{name}} Phone {{phone}}", encoding="utf-8")
    current.write_text("Name Alice Phone {{phone}}", encoding="utf-8")
    scan = inspect_delivery(current, {
        "patches": [{"address": "line:0/offset:0/slot:0", "value": "Alice"}],
        "missing": ["Phone"], "missing_targets": {"Phone": [{"address": "line:0/offset:0"}]},
    }, original=original)
    assert scan["remaining_placeholder_count"] == scan["unresolved_count"] == 1


def test_cross_paragraph_marker_never_claims_a_stable_word_slot(tmp_path):
    doc = Document()
    cell = doc.add_table(rows=1, cols=1).cell(0, 0)
    cell.text = "{{name"
    cell.add_paragraph("}}")
    path = tmp_path / "split.docx"
    doc.save(path)
    scan = inspect_delivery(path, {}, original=path)
    assert scan["remaining_placeholder_count"] == 1
    assert "slot_index" not in scan["remaining_placeholders"][0]


def test_filename_search_opens_templates_and_nontext_sources_without_fake_addresses(app_workspace):
    client, store, ws, _, _ = app_workspace
    book, raw = Workbook(), io.BytesIO()
    book.active["A1"] = "{{name}}"
    book.save(raw)
    book.close()
    template = store.add_document(ws, "志愿服务报名表.xlsx", "template", raw.getvalue())["id"]
    writer, raw_pdf = PdfWriter(), io.BytesIO()
    writer.add_blank_page(width=300, height=300)
    writer.write(raw_pdf)
    source = store.add_document(ws, "志愿证明扫描件.pdf", "source", raw_pdf.getvalue())["id"]
    assert store.document(ws, source)["blocks"] == []
    other = store.create_workspace("Private")["id"]
    store.add_document(other, "志愿证明扫描件.pdf", "source", raw_pdf.getvalue())
    for name, document_id, role in (
        ("志愿服务报名表.xlsx", template, "template"),
        ("志愿证明扫描件.pdf", source, "source"),
    ):
        response = client.get(f"/api/workspaces/{ws}/search", params={"q": name})
        assert response.status_code == 200
        [hit] = response.json()["documents"]
        assert hit["document_id"] == document_id and hit["role"] == role
        assert "address" not in hit and "offset" not in hit
        assert client.get(f"/api/workspaces/{ws}/documents/{document_id}").status_code == 200



def test_phase2_delivery_spans_inline_date_richtext_header_grid_and_theme_font(tmp_path):
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    from openpyxl import Workbook
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont

    from folio.documents.delivery import inspect_delivery
    from folio.documents.preview_grid import table_grids
    from folio.documents.text import write_text_form
    from folio.documents.word_text import set_east_asia_font
    from folio.documents.xlsx_write import write_xlsx

    # 1) Whitespace-padded Word table cell + filled "__" value does not mis-attribute slot_index.
    orig_docx = tmp_path / "ws_cell.docx"
    filled_docx = tmp_path / "ws_cell_filled.docx"
    doc = Document()
    tbl = doc.add_table(rows=1, cols=1)
    tbl.cell(0, 0).paragraphs[0].text = "  {{a}}  "
    tbl.cell(0, 0).add_paragraph("  {{b}}  ")
    hdr_tbl = doc.sections[0].header.add_table(rows=1, cols=1, width=1000000)
    hdr_tbl.cell(0, 0).text = "{{doc_no}}"
    run = doc.add_paragraph().add_run("中文")
    run._element.get_or_add_rPr().append(
        parse_xml(f'<w:rFonts {nsdecls("w")} w:asciiTheme="minorHAnsi" w:eastAsiaTheme="minorEA"/>')
    )
    set_east_asia_font(run, "黑体")
    rfonts = run._element.rPr.find(qn("w:rFonts"))
    assert rfonts.get(qn("w:eastAsiaTheme")) is None and rfonts.get(qn("w:eastAsia")) == "黑体"
    doc.save(orig_docx)

    doc2 = Document(orig_docx)
    doc2.tables[0].cell(0, 0).paragraphs[0].text = "foo__bar"
    doc2.save(filled_docx)
    scan = inspect_delivery(
        filled_docx,
        {"patches": [{"address": "table:0/row:0/cell:0", "slot_index": 0, "value": "foo__bar"}]},
        original=orig_docx,
    )
    assert any(
        item["address"] == "table:0/row:0/cell:0" and item.get("slot_index") == 1
        for item in scan["remaining_placeholders"]
    )
    assert not any(
        item["address"] == "table:0/row:0/cell:0" and item.get("slot_index") == 0
        for item in scan["remaining_placeholders"]
    )
    grids = table_grids(orig_docx)
    assert any(grid["id"].startswith("header:0/table:0") for grid in grids)

    # 2) Inline date in .txt omits 00:00:00 and rejects Unicode line separator \u2028.
    orig_txt = tmp_path / "form.txt"
    out_txt = tmp_path / "form_out.txt"
    orig_txt.write_text("日期：{{d}}\n", encoding="utf-8")
    write_text_form(
        orig_txt,
        out_txt,
        [{"address": "line:0/offset:0", "value": "2026-05-01", "data_type": "date"}],
        original=orig_txt,
    )
    assert out_txt.read_text(encoding="utf-8") == "日期：2026-05-01\n"
    with pytest.raises(ValueError, match="单行"):
        write_text_form(
            orig_txt,
            out_txt,
            [{"address": "line:0/offset:0", "value": "a\u2028b"}],
            original=orig_txt,
        )

    # 3) CellRichText clearing styled block to plain string passes readback.
    orig_xlsx = tmp_path / "rich.xlsx"
    out_xlsx = tmp_path / "rich_out.xlsx"
    wb = Workbook()
    wb.active["A1"] = CellRichText(["姓名：", TextBlock(InlineFont(b=True), "{{name}}")])
    wb.save(orig_xlsx)
    wb.close()
    write_xlsx(
        orig_xlsx,
        out_xlsx,
        [{"address": "Sheet!A1", "value": "", "placeholder": "{{name}}"}],
        [],
        original=orig_xlsx,
    )
