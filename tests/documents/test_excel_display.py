import io
import json
import logging
from datetime import time
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from folio.api import create_app
from folio.config import Settings
from folio.documents import parse
from folio.documents.xlsx_display import cell_display
from folio.storage.library import replace_source_index
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch, RowBatch
from folio.tools.models import Derivation, NumericInput, SourceRange


def _source_bytes(compact=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "Roster"
    sheet.append(["Identifier", "Rate", "Count"])
    sheet.append([2041, 0.95, 100])
    sheet["A2"].number_format = "000000"
    sheet["B2"].number_format = "0%"
    if compact:
        for row in range(3, 132):
            sheet.cell(row, 16, "Extra")
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def _template_bytes(suffix):
    output = io.BytesIO()
    if suffix == ".xlsx":
        book = Workbook()
        book.active.title = "Form"
        book.active.append(["Identifier", "Rate"])
        book.save(output)
        book.close()
    else:
        document = Document()
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Identifier"
        table.cell(0, 1).text = "Rate"
        document.save(output)
    return output.getvalue()


def _citation(document, address, quote, mode="display"):
    return Citation(document_id=document, address=address, quote=quote, value_mode=mode)


@pytest.mark.parametrize(
    ("compact", "suffix", "method"),
    [
        (False, ".xlsx", "patches"),
        (True, ".xlsx", "batch"),
        (False, ".docx", "patches"),
        (True, ".docx", "batch"),
    ],
)
def test_source_display_survives_citation_and_cross_format_copy(tmp_path, compact, suffix, method):
    store = Store(tmp_path)
    workspace = store.create_workspace("Display")["id"]
    source_bytes, target_bytes = _source_bytes(compact), _template_bytes(suffix)
    source = store.add_document(workspace, "Roster.xlsx", "source", source_bytes)["id"]
    target = store.add_document(workspace, "Form" + suffix, "template", target_bytes)["id"]
    task = store.create_task(workspace, "Copy displayed values", target)["id"]
    ops = DocumentTools(store, workspace, task)
    indexed = store.document(workspace, source)["blocks"]
    cells = {cell["address"]: cell for block in indexed
             for cell in block.get("cells", [block])}
    assert cells["Roster!A2"]["raw_value"] == 2041
    assert cells["Roster!A2"]["display_text"] == "002041"
    assert cells["Roster!B2"]["raw_value"] == 0.95
    assert cells["Roster!B2"]["display_text"] == "95%"
    if method == "patches":
        addresses = ["Form!A2", "Form!B2"] if suffix == ".xlsx" else [
            "table:0/row:1/cell:0", "table:0/row:1/cell:1",
        ]
        result = ops.fill(target, [
            Patch(address=addresses[0], value="002041", data_type="identifier",
                  sources=[_citation(source, "Roster!A2", "002041")]),
            Patch(address=addresses[1], value="95%", data_type="text",
                  sources=[_citation(source, "Roster!B2", "95%")]),
        ])
    else:
        destination = {"sheet": "Form", "start_row": 2} if suffix == ".xlsx" else {
            "table": 0, "start_row": 1,
        }
        result = ops.fill(target, batches=[RowBatch(
            **destination, headers=["Identifier", "Rate"],
            source=SourceRange(document_id=source, sheet="Roster", start_row=2, end_row=2,
                               columns=["A", "B"]),
        )])
    output = store.artifact(workspace, result["artifact_id"])
    report = json.loads(output["report"])
    assert [patch["value"] for patch in report["patches"]] == ["002041", "95%"]
    assert all(patch["sources"][0]["value_mode"] == "display" for patch in report["patches"])
    if suffix == ".xlsx":
        book = load_workbook(output["path"])
        try:
            assert [book.active.cell(2, col).value for col in (1, 2)] == ["002041", "95%"]
            assert all(book.active.cell(2, col).data_type == "s" for col in (1, 2))
        finally:
            book.close()
    else:
        assert [cell.text for cell in Document(output["path"]).tables[0].rows[1].cells] == [
            "002041", "95%",
        ]
    assert Path(store.document(workspace, source)["path"]).read_bytes() == source_bytes
    assert Path(store.document(workspace, target)["path"]).read_bytes() == target_bytes


@pytest.mark.parametrize("compact", [False, True])
def test_formatted_numbers_require_explicit_raw_evidence_for_arithmetic(tmp_path, compact):
    store = Store(tmp_path)
    workspace = store.create_workspace("Arithmetic")["id"]
    source = store.add_document(workspace, "Roster.xlsx", "source", _source_bytes(compact))["id"]
    task = store.create_task(workspace, "Calculate using raw values", None)["id"]
    ops = DocumentTools(store, workspace, task)
    for value in (95, 0.95):
        with pytest.raises(ValueError, match="value_mode=raw"):
            ops.extract([Patch(address="Rate", value=value,
                               sources=[_citation(source, "Roster!B2", "95%")])])
    with pytest.raises(ValueError, match="数值与引用原文不匹配"):
        ops.extract([Patch(address="Rate", value=95,
                           sources=[_citation(source, "Roster!B2", "0.95", "raw")])])
    with pytest.raises(ValueError, match="前导零或百分号"):
        ops.extract([Patch(address="Identifier", value="2041", data_type="identifier",
                           sources=[_citation(source, "Roster!A2", "2041")])])
    for address, quote, wrong in (("Roster!A2", "002041", "1002041"),
                                   ("Roster!B2", "95%", "195%")):
        with pytest.raises(ValueError, match="前导零或百分号"):
            ops.extract([Patch(address="Value", value=wrong,
                               sources=[_citation(source, address, quote)])])
    result = ops.extract([Patch(
        address="Effective count", value=95,
        sources=[_citation(source, "Roster!B2", "0.95", "raw")],
        derivation=Derivation(operation="product", output_unit="1", inputs=[
            NumericInput(value=0.95, unit="1",
                         sources=[_citation(source, "Roster!B2", "0.95", "raw")]),
            NumericInput(value=100, unit="1",
                         sources=[_citation(source, "Roster!C2", "100", "raw")]),
        ]),
    )])
    field = result["report"]["fields"][0]
    assert field["value"] == 95
    assert field["derivation"]["inputs"][0]["value"] == 0.95
    assert field["derivation"]["inputs"][0]["sources"][0]["value_mode"] == "raw"


def test_display_migration_reindexes_old_workbook_and_preserves_original_report(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Legacy")["id"]
    source = store.add_document(workspace, "Roster.xlsx", "source", _source_bytes())["id"]
    source_path = Path(store.document(workspace, source)["path"])
    original = source_path.read_bytes()
    old_blocks = [{"address": "Roster!A2", "text": "2041"},
                  {"address": "Roster!B2", "text": "0.95"}]
    task = store.create_task(workspace, "Old extraction", None)["id"]
    old_report = {"kind": "extraction", "fields": [{"address": "Rate", "value": 0.95,
                  "sources": [{"document_id": source, "address": "Roster!B2", "quote": "0.95"}]}]}
    artifact_path = tmp_path / workspace / "outputs" / "old.json"
    artifact_path.parent.mkdir(parents=True)
    artifact_path.write_text(json.dumps(old_report), encoding="utf-8")
    store.save_artifact(workspace, task, "legacy-report", artifact_path, old_report, "old.json")
    store.finish_task(workspace, task, "completed")
    with store.connect() as conn:
        conn.execute("UPDATE documents SET blocks=? WHERE workspace=? AND id=?",
                     (json.dumps(old_blocks), workspace, source))
        replace_source_index(conn, workspace, source, old_blocks)
        conn.execute("ALTER TABLE documents DROP COLUMN display_version")
        conn.execute("ALTER TABLE search_blocks DROP COLUMN search_text")
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        blocks = client.get(f"/api/workspaces/{workspace}/documents/{source}").json()["blocks"]
        indexed = {block["address"]: block for block in blocks}
        assert indexed["Roster!A2"]["text"] == "002041"
        assert indexed["Roster!B2"]["text"] == "95%"
        assert indexed["Roster!B2"]["raw_value"] == 0.95
        for query in ("002041", "95%", "0.95"):
            results = client.get(f"/api/workspaces/{workspace}/search", params={"q": query}).json()
            assert any(hit["document_id"] == source for hit in results["documents"])
        assert json.loads(store.artifact(workspace, "legacy-report")["report"]) == old_report
    assert source_path.read_bytes() == original


def test_unknown_excel_format_is_visible_and_warns_without_contents(tmp_path, caplog):
    book = Workbook()
    book.active["A1"] = 0.95
    book.active["A1"].number_format = '[Blue][>=0.5]"private-label"0.0%'
    file = tmp_path / "custom.xlsx"
    book.save(file)
    book.close()
    with caplog.at_level(logging.WARNING):
        [block] = parse(file)
    assert block["text"] == "0.95"
    assert block["raw_value"] == 0.95
    assert block["format_supported"] is False
    assert "原始值" in block["format_notice"]
    assert "fell back" in caplog.text
    assert "private-label" not in caplog.text and "0.95" not in caplog.text


def test_supported_excel_display_format_and_time_only_serial():
    for value, format_code, expected in [
        (2041, "000000", "002041"),
        (0.95, "0%", "95%"),
        (-0.125, "0.0%", "-12.5%"),
        (1234.5, "#,##0.00", "1,234.50"),
        (-32.5, "$0.00", "-$32.50"),
    ]:
        result = cell_display(value, format_code)
        assert result["display_text"] == expected and result["raw_value"] == value
        assert result["format_supported"] is True

    value = time(12, 0)
    for code in ("yyyy-mm-dd", "yyyy/mm/dd", "yyyy-mm-dd h:mm:ss"):
        result = cell_display(value, code)
        assert result["raw_value"] == result["display_text"] == "12:00:00"
        assert not result["format_supported"]
        assert "原始值" in result["format_notice"]
    assert cell_display(value, "h:mm")["display_text"] == "12:00"
