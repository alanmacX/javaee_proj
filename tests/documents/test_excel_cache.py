import io
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from openpyxl.worksheet.formula import ArrayFormula

from folio.api import create_app
from folio.config import Settings
from folio.documents import parse
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch, RowBatch
from folio.tools.models import Derivation, NumericInput, SourceRange

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _workbook(cache, compact=False):
    book = Workbook()
    book.active.title = "Numbers"
    book.active["A1"] = 95
    book.active["B1"] = "=A1/100"
    book.active["B1"].number_format = "0%"
    book.active["C1"] = "=1/2"
    book.active["C1"].number_format = "0%"
    if compact:
        for row in range(2, 132):
            book.active.cell(row, 16, "Extra")
    initial = io.BytesIO()
    book.save(initial)
    book.close()
    output = io.BytesIO()
    with ZipFile(initial) as source, ZipFile(output, "w") as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(data)
                cell = root.find(".//m:c[@r='B1']", _NS)
                value = cell.find("m:v", _NS)
                if cache is not None:
                    value.text = str(cache)
                    if isinstance(cache, str):
                        cell.set("t", "e")
                data = ET.tostring(root, encoding="utf-8")
            target.writestr(item, data)
    return output.getvalue()


def _cell(blocks, address):
    return next(cell for block in blocks for cell in block.get("cells", [block])
                if cell["address"] == address)


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("cache,status,display", [
    (0.95, "available_unverified", "95%"),
    (0.8, "available_unverified", "80%"),  # A stale cache must remain explicitly unverified.
    (None, "unavailable", None),
    ("#DIV/0!", "error", "#DIV/0!"),
])
def test_formula_cache_is_read_only_labelled_and_never_substitutes_formula(
    tmp_path, compact, cache, status, display
):
    content = _workbook(cache, compact)
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Formula cache")["id"]
        source = store.add_document(workspace, "cache.xlsx", "source", content)["id"]
        response = client.get(
            f"/api/workspaces/{workspace}/documents/{source}", params={"limit": 100}
        )
        assert response.status_code == 200
        cell = _cell(response.json()["blocks"], "Numbers!B1")
        assert cell["raw_value"] == cell["display_text"] == "=A1/100"
        assert cell["cell_type"] == "f"
        assert cell["cached_value_status"] == status
        assert cell["cached_raw_value"] == cache
        assert cell["cached_display_text"] == display
        assert cell["formula_notice"]
        assert Path(store.document(workspace, source)["path"]).read_bytes() == content


@pytest.mark.parametrize("compact", [False, True])
def test_formula_cache_cannot_become_unverified_fill_or_calculation_evidence(tmp_path, compact):
    store = Store(tmp_path)
    workspace = store.create_workspace("References")["id"]
    source = store.add_document(workspace, "cache.xlsx", "source", _workbook(0.95, compact))["id"]
    task = store.create_task(workspace, "Use divisor 100", None)["id"]
    ops = DocumentTools(store, workspace, task)

    def citation(address, quote):
        return Citation(document_id=source, address=address, quote=quote)

    for value, quote in (("95%", "95%"), (0.95, "=A1/100")):
        with pytest.raises(ValueError, match="公式缓存|公式及"):
            ops.extract([Patch(address="Rate", value=value,
                               sources=[citation("Numbers!B1", quote)])])
    with pytest.raises(ValueError, match="公式缓存|公式及"):
        ops.extract([Patch(address="Operand", value=1,
                           sources=[citation("Numbers!C1", "1")])])
    target_book = Workbook()
    target_book.active.append(["Rate"])
    buffer = io.BytesIO()
    target_book.save(buffer)
    target_book.close()
    target = store.add_document(workspace, "target.xlsx", "template", buffer.getvalue())["id"]
    with pytest.raises(ValueError, match="公式"):
        ops.fill(target, batches=[RowBatch(
            sheet="Sheet", start_row=2, headers=["Rate"],
            source=SourceRange(document_id=source, sheet="Numbers", start_row=1, end_row=1,
                               columns=["B"]),
        )])
    assert store.artifacts(workspace, task) == []
    literal = ops.extract([Patch(address="Formula text", value="=A1/100",
                                 sources=[citation("Numbers!B1", "=A1/100")])])
    assert literal["report"]["fields"][0]["value"] == "=A1/100"
    calculated = ops.extract([Patch(
        address="Verified rate", value=0.95, sources=[citation("Numbers!A1", "95")],
        derivation=Derivation(operation="quotient", output_unit="1", inputs=[
            NumericInput(value=95, unit="1", sources=[citation("Numbers!A1", "95")]),
            NumericInput(value=100, unit="1", sources=[
                Citation(document_id="task_input", address="request", quote="100")
            ]),
        ]),
    )])
    assert calculated["report"]["fields"][0]["value"] == 0.95


def test_existing_formula_metadata_gets_cache_notice_without_rewriting_original(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Old metadata")["id"]
    content = _workbook(0.95)
    source = store.add_document(workspace, "source.xlsx", "source", content)["id"]
    original = Path(store.document(workspace, source)["path"])
    blocks = store.document(workspace, source)["blocks"]
    for block in blocks:
        for key in (
            "cached_raw_value", "cached_display_text", "cached_value_status", "formula_notice"
        ):
            block.pop(key, None)
    with store.connect() as conn:
        conn.execute("UPDATE documents SET blocks=?,display_version=1 WHERE workspace=? AND id=?",
                     (json.dumps(blocks), workspace, source))
    migrated = Store(tmp_path)
    formula = _cell(migrated.document(workspace, source)["blocks"], "Numbers!B1")
    assert formula["cached_value_status"] == "available_unverified"
    assert formula["cached_display_text"] == "95%"
    assert original.read_bytes() == content


@pytest.mark.parametrize("compact", [False, True])
def test_array_formula_followers_are_unverified_results_not_source_constants(tmp_path, compact):
    book = Workbook()
    sheet = book.active
    sheet["A1"], sheet["A2"] = 95, 75
    sheet["B1"] = ArrayFormula(ref="B1:B2", text="=A1:A2/100")
    sheet["B2"] = 0.75
    sheet["B1"].number_format = sheet["B2"].number_format = "0%"
    if compact:
        for row in range(3, 132):
            sheet.cell(row, 16, "Extra")
    source_file = tmp_path / "array.xlsx"
    book.save(source_file)
    book.close()
    follower = _cell(parse(source_file), "Sheet!B2")
    assert follower["cell_type"] == "array_result"
    assert follower["cached_value_status"] == "available_unverified"
    assert follower["cached_display_text"] == "75%"
    assert follower["formula_anchor"] == "Sheet!B1"
    store = Store(tmp_path / "store")
    workspace = store.create_workspace("Array")["id"]
    source = store.add_document(workspace, "array.xlsx", "source", source_file.read_bytes())["id"]
    task = store.create_task(workspace, "Read", None)["id"]
    with pytest.raises(ValueError, match="公式缓存|公式及"):
        DocumentTools(store, workspace, task).extract([Patch(
            address="Rate", value="75%",
            sources=[Citation(document_id=source,
                              address="Sheet!A2:B2" if compact else "Sheet!B2",
                              quote="B: 75%" if compact else "75%")],
        )])



def test_xlsx_cache_self_closing_cell_never_swallows_adjacent_cell(tmp_path):
    from zipfile import ZipFile

    from folio.documents.xlsx_cache import preserve_formula_caches

    source = tmp_path / "source.xlsx"
    target = tmp_path / "target.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Sheet1"
    sheet["A1"] = None
    sheet["B1"] = "IMPORTANT_DATA"
    sheet["C1"] = "=1+1"
    book.save(source)
    book.save(target)
    book.close()

    def rewrite_sheet(path, xml_bytes):
        with ZipFile(path) as zin:
            items = [(info, zin.read(info.filename)) for info in zin.infolist()]
        with ZipFile(path, "w") as zout:
            for info, data in items:
                if info.filename == "xl/worksheets/sheet1.xml":
                    data = xml_bytes
                zout.writestr(info, data)

    src_xml = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<sheetData>"
        b'<row r="1">'
        b'<c r="A1" s="1"><f t="array" ref="A1:A2">1+1</f><v>2</v></c>'
        b'<c r="B1" t="inlineStr"><is><t>IMPORTANT_DATA</t></is></c>'
        b'<c r="C1"><f>SUM(1,2)</f><v>3</v></c>'
        b"</row>"
        b'<row r="2"><c r="A2" t="inlineStr"><is><t>STALE</t></is></c></row>'
        b"</sheetData></worksheet>"
    )
    tgt_xml = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b"<sheetData>"
        b'<row r="1">'
        b'<c r="A1" s="1"/>'
        b'<c r="B1" t="inlineStr"><is><t>IMPORTANT_DATA</t></is></c>'
        b'<c r="C1"><f>SUM(1,2)</f></c>'
        b"</row>"
        b'<row r="2"><c r="A2" t="inlineStr"><is><t>STALE</t></is></c></row>'
        b"</sheetData></worksheet>"
    )
    rewrite_sheet(source, src_xml)
    rewrite_sheet(target, tgt_xml)
    preserve_formula_caches(source, target, changed=set())
    with ZipFile(target) as zf:
        result_xml = zf.read("xl/worksheets/sheet1.xml")
    assert b"IMPORTANT_DATA" in result_xml
    assert b"<v>3</v>" in result_xml
    assert b"STALE" not in result_xml
    assert b'<c r="A2"></c>' in result_xml
