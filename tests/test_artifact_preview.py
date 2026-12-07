from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fastapi.testclient import TestClient
from openpyxl import Workbook
from openpyxl.styles import Font

from folio.api import create_app
from folio.config import Settings
from folio.documents import parse
from folio.documents.preview_grid import table_grids
from folio.storage.common import uid


def test_artifact_api_keeps_paginated_blocks_and_exposes_complete_workbook_grid(tmp_path):
    path = tmp_path / "workbook.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "清单"
    sheet.append(["条目", "原文", None, "数量", "状态"])
    sheet.merge_cells("B1:C2")
    for row in range(2, 102):
        sheet.cell(row, 1, f"条目 {row}")
        sheet.cell(row, 4, row)
    sheet["E101"] = "完成"
    sheet["E100"] = "=1+1"
    sheet["XFD1048576"].font = Font(bold=True)
    notes = book.create_sheet("附!注")
    notes["B3"] = "留档"
    book.save(path)
    book.close()

    report = {"kind": "template_fill", "patches": [{"address": "清单!E101", "value": "完成"}]}
    app = create_app(Settings(data_dir=tmp_path / "data", api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("清单核对")["id"]
        task = store.create_task(workspace, "填写清单", None)["id"]
        artifact = uid()
        store.save_artifact(workspace, task, artifact, path, report, "清单.xlsx")
        url = f"/api/workspaces/{workspace}/artifacts/{artifact}"
        response = client.get(url, params={"offset": 2, "limit": 1})
        assert response.status_code == 200
        payload = response.json()
        other = store.create_workspace("其他工作区")["id"]
        assert client.get(url.replace(workspace, other)).status_code == 404

    legacy_blocks = parse(path)
    assert payload["name"] == "清单.xlsx"
    assert {key: payload["report"][key] for key in report} == report
    assert payload["report"]["remaining_placeholder_count"] == 0
    assert payload["blocks"] == legacy_blocks[2:3]
    assert payload["total"] == len(legacy_blocks)
    grid, appendix = payload["grids"]
    assert (grid["id"], grid["label"]) == ("清单", "清单")
    assert grid["columns"] == ["A", "B", "C", "D", "E"]
    assert len(grid["rows"]) == 101
    assert grid["rows"][0]["cells"][1] == {
        "address": "清单!B1",
        "value": "原文",
        "rowSpan": 2,
        "colSpan": 2,
    }
    assert [cell["address"] for cell in grid["rows"][1]["cells"]] == [
        "清单!A2",
        "清单!D2",
        "清单!E2",
    ]
    assert grid["rows"][1]["cells"][-1]["value"] == ""
    assert grid["rows"][99]["cells"][-1]["value"] == "=1+1"
    assert grid["rows"][100]["cells"][-1]["address"] == report["patches"][0]["address"]
    assert grid["rows"][100]["cells"][-1]["value"] == report["patches"][0]["value"]
    assert appendix["columns"] == ["B"]
    assert appendix["rows"][0]["label"] == "3"
    assert appendix["rows"][0]["cells"][0]["address"] == "附!注!B3"


def test_word_grids_keep_rectangular_merges_omitted_positions_and_nested_addresses(tmp_path):
    path = tmp_path / "document.docx"
    doc = Document()
    doc.add_paragraph("正文")
    first = doc.add_table(rows=3, cols=3)
    merged = first.cell(0, 0).merge(first.cell(1, 1))
    merged.text = "合并值"
    first.cell(0, 2).text = "右侧"
    heading = OxmlElement("w:tblHeader")
    first.rows[0]._tr.get_or_add_trPr().append(heading)

    row = first.rows[2]
    row._tr.remove(row._tr.tc_lst[0])
    before = OxmlElement("w:gridBefore")
    before.set(qn("w:val"), "1")
    row._tr.get_or_add_trPr().append(before)
    row.cells[0].text = "空列后的格"
    row.cells[1].add_table(rows=1, cols=1).cell(0, 0).text = "子表格值"

    second = doc.add_table(rows=1, cols=1)
    second.cell(0, 0).text = "其他表格"
    doc.save(path)

    grid, child, other = table_grids(path)
    assert [grid["label"], other["label"]] == ["表格 1", "表格 2"]
    assert grid["columns"] == ["1", "2", "3"]
    assert grid["rows"][0]["isHeader"] is True
    assert grid["rows"][0]["cells"][0] == {
        "address": "table:0/row:0/cell:0",
        "value": "合并值",
        "rowSpan": 2,
        "colSpan": 2,
    }
    assert [cell["address"] for cell in grid["rows"][1]["cells"]] == ["table:0/row:1/cell:2"]
    assert [cell["address"] for cell in grid["rows"][2]["cells"]] == [
        None,
        "table:0/row:2/cell:0",
        "table:0/row:2/cell:1",
    ]
    assert child["rows"][0]["cells"][0]["address"] == "table:0/row:2/cell:1/subtable:0/row:0/cell:0"
    assert child["rows"][0]["cells"][0]["value"] == "子表格值"

    expected = {
        block["address"]: block["text"]
        for block in parse(path)
        if block["address"].startswith("table:")
    }
    actual = {
        cell["address"]: cell["value"]
        for table in (grid, child, other)
        for row in table["rows"]
        for cell in row["cells"]
        if cell["address"] is not None
    }
    assert actual == expected


def test_sparse_workbook_grid_does_not_drop_far_written_cells(tmp_path):
    path = tmp_path / "sparse.xlsx"
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "首条"
    sheet.merge_cells("A1:C4")
    sheet["D2"] = "合并区域旁的值"
    sheet["XFD1048576"] = "末条"
    written = f"{sheet.title}!XFC1048575"
    book.save(path)
    book.close()

    [grid] = table_grids(path, written_addresses=[written])
    assert grid["columns"] == ["A", "C", "D", "XFC", "XFD"]
    assert [row["label"] for row in grid["rows"]] == ["1", "2", "4", "1048575", "1048576"]
    anchor = grid["rows"][0]["cells"][0]
    assert (anchor["rowSpan"], anchor["colSpan"]) == (3, 2)
    assert (anchor["sourceRowSpan"], anchor["sourceColSpan"]) == (4, 3)
    assert grid["rows"][1]["cells"][0]["value"] == "合并区域旁的值"
    assert grid["rows"][3]["cells"][1]["address"] == written
    assert grid["rows"][3]["cells"][1]["value"] == ""
    assert grid["rows"][-1]["cells"][-1]["address"].endswith("!XFD1048576")
    assert grid["rows"][-1]["cells"][-1]["value"] == "末条"


def test_workbook_grid_tolerates_overlapping_merges_accepted_by_block_reader(tmp_path):
    path = tmp_path / "overlap.xlsx"
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "保留的合并格"
    sheet.merge_cells("A1:B3")
    sheet.merge_cells("A2:C2")
    sheet["D3"] = "相邻值"
    book.save(path)
    book.close()

    assert parse(path)[0]["text"] == "保留的合并格"
    [grid] = table_grids(path)
    assert grid["rows"][0]["cells"][0]["rowSpan"] == 3
    assert grid["rows"][2]["cells"][-1]["value"] == "相邻值"
