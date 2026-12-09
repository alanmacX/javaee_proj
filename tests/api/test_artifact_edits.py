from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.worksheet.formula import ArrayFormula

from folio.api import create_app
from folio.config import Settings
from folio.tools import DocumentTools


@pytest.fixture
def workspace_client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("资料复核")["id"]
        yield client, store, workspace


def _bytes(document):
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def _tool(store, workspace, task_id, name):
    return next(
        tool for tool in DocumentTools(store, workspace, task_id).as_tools() if tool.name == name
    )


def _filled(store, workspace, name, contents, patches, missing_items):
    template = store.add_document(workspace, name, "template", contents)
    quote = "货单 A：10 件"
    source = store.add_document(workspace, "出入库记录.txt", "source", quote.encode("utf-8"))
    task_id = store.create_task(workspace, "整理货单", template["id"])["id"]
    sources = [{"document_id": source["id"], "address": "line:0/offset:0", "quote": quote}]
    result = _tool(store, workspace, task_id, "fill_template").invoke(
        {
            "template_id": template["id"],
            "patches": [
                {"address": address, "value": value, "sources": sources}
                for address, value in patches
            ],
            "missing_items": missing_items,
        }
    )
    assert "error" not in result, result
    store.finish_task(workspace, task_id, "completed")
    return task_id, template["id"], result["artifact_id"]


def _grid_cells(preview):
    return {
        cell["address"]: cell
        for grid in preview["grids"]
        for row in grid["rows"]
        for cell in row["cells"]
    }


def _edit(client, url, changes, resolved_missing=()):
    return client.post(
        url + "/edit",
        json={
            "edits": [{"address": address, "value": value} for address, value in changes],
            "resolved_missing": list(resolved_missing),
        },
    )


def test_excel_edit_preserves_evidence_styles_formulas_and_prior_download(workspace_client):
    client, store, workspace = workspace_client
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "登记"
    sheet.append(["货单", "数量", "地点", "合计", "保留", "备注"])
    sheet.append(["货单：{{编号}}", "{{数量}}", None, "=B2*2", "——", "合并备注"])
    sheet["A2"].font = Font(italic=True)
    sheet["C2"].number_format = "@"
    sheet["B3"] = ArrayFormula("B3:B4", "=ROW(B3:B4)")
    sheet["C6"].number_format = "yyyy-mm-dd"
    sheet.merge_cells("F2:G2")
    raw = _bytes(workbook)
    workbook.close()
    missing = ["地点（登记!C2）", "签字已在线下补全", "验收日期：登记!C6"]
    missing_items = [
        {"description": missing[0], "targets": [{"address": "登记!C2"}]},
        {"description": missing[1], "targets": []},
        {"description": missing[2], "targets": [{"address": "登记!C6"}]},
    ]
    task, template, artifact = _filled(
        store, workspace, "登记.xlsx", raw, [("登记!A2", "A"), ("登记!B2", 10)], missing_items
    )
    base = f"/api/workspaces/{workspace}"
    url = f"{base}/artifacts/{artifact}"
    prior_bytes = client.get(url + "/download").content
    preview = client.get(url).json()
    original_patches = {patch["address"]: patch for patch in preview["report"]["patches"]}
    assert preview["missing_addresses"] == {missing[0]: "登记!C2", missing[2]: "登记!C6"}
    cells = _grid_cells(preview)
    assert cells["登记!A2"]["editable"]
    assert cells["登记!A2"]["edit_value"] == "A"
    assert cells["登记!C2"]["editable"]
    assert cells["登记!B2"]["edit_type"] == "number"
    assert cells["登记!C6"]["edit_type"] == "date"

    for changes in ([], [("登记!C2", " ")], [("登记!C2", "待填")], [("登记!B2", 12)]):
        response = _edit(client, url, changes, [missing[0]])
        assert response.status_code == 422
        assert "登记!C2" in response.text

    for address in ["登记!A1", "登记!D2", "登记!B4", "登记!E2", "登记!G2"]:
        assert not cells.get(address, {}).get("editable")
        invalid = _edit(client, url, [("登记!C2", "待回滚"), (address, "越权")], [missing[0]])
        assert invalid.status_code == 422, (address, invalid.text)
    assert _edit(client, url, [("登记!B2", "十")]).status_code == 422
    assert [item["id"] for item in store.artifacts(workspace, task)] == [artifact]
    assert client.get(url).json()["report"]["missing"] == missing

    response = _edit(client, url, [("登记!A2", "B"), ("登记!C2", "仓库")], [missing[0]])
    assert response.status_code == 201, response.text
    edited = response.json()
    assert edited["id"] != artifact
    assert edited["report"]["parent_artifact_id"] == artifact
    assert edited["report"]["missing"] == missing[1:]
    patches = {patch["address"]: patch for patch in edited["report"]["patches"]}
    assert patches["登记!B2"] == original_patches["登记!B2"]
    for address, value in [("登记!A2", "B"), ("登记!C2", "仓库")]:
        assert patches[address]["value"] == value
        assert patches[address]["source"] == "人工修订"
        assert not patches[address].get("sources")

    revised_bytes = client.get(edited["download_url"]).content
    result = load_workbook(BytesIO(revised_bytes))
    try:
        sheet = result["登记"]
        assert sheet["A1"].value == "货单"
        assert sheet["A2"].value == "货单：B"
        assert sheet["A2"].font.italic
        assert sheet["B2"].value == 10
        assert sheet["C2"].value == "仓库"
        assert sheet["C2"].number_format == "@"
        assert sheet["D2"].value == "=B2*2"
        assert sheet["B3"].value.ref == "B3:B4"
        assert sheet["E2"].value == "——"
        assert "F2:G2" in sheet.merged_cells
    finally:
        result.close()

    revision_url = f"{base}/artifacts/{edited['id']}"
    assert _edit(client, url, [("登记!A2", "C")]).status_code == 409
    response = client.post(revision_url + "/edit", json={"resolved_missing": [missing[1]]})
    assert response.status_code == 201, response.text
    resolved = response.json()
    assert resolved["report"]["parent_artifact_id"] == edited["id"]
    assert resolved["report"]["missing"] == [missing[2]]
    assert resolved["report"]["patches"] == edited["report"]["patches"]
    versions = resolved["versions"]
    assert [(item["version"], item["id"]) for item in versions] == [
        (1, artifact),
        (2, edited["id"]),
        (3, resolved["id"]),
    ]
    assert client.get(url).json()["versions"] == versions
    assert [client.get(item["download_url"]).content for item in versions] == [
        prior_bytes,
        revised_bytes,
        revised_bytes,
    ]
    latest = client.get(f"{base}/tasks/{task}").json()["artifacts"]
    assert [item["id"] for item in latest] == [resolved["id"]]
    assert client.get(f"{base}/documents/{template}/download").content == raw


def test_word_edit_preserves_styled_runs_headers_and_merged_cells(workspace_client):
    client, store, workspace = workspace_client
    document = Document()
    document.add_paragraph("固定标题")
    table = document.add_table(rows=3, cols=3)
    table.style = "Table Grid"
    for cell, label in zip(table.rows[0].cells, ("标签", "仓库", "公式"), strict=True):
        cell.text = label
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    paragraph = table.cell(1, 0).paragraphs[0]
    paragraph.add_run("货单：").italic = True
    paragraph.add_run("{{编号}}").bold = True
    table.cell(1, 1).paragraphs[0].add_run("{{仓库}}").underline = True
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "=1+1")
    table.cell(1, 2).paragraphs[0]._p.append(field)
    table.cell(2, 0).merge(table.cell(2, 1)).text = "合并说明"
    table.cell(2, 2).text = "--"
    raw = _bytes(document)
    address = "table:0/row:1/cell:0"
    slot = "table:0/row:1/cell:1"
    missing = f"仓库（{slot}）"
    _, template, artifact = _filled(
        store,
        workspace,
        "登记.docx",
        raw,
        [(address, "A")],
        [{"description": missing, "targets": [{"address": slot}]}],
    )
    base = f"/api/workspaces/{workspace}"
    url = f"{base}/artifacts/{artifact}"
    cells = _grid_cells(client.get(url).json())
    assert cells[address]["editable"]
    assert cells[slot]["editable"]
    assert _edit(client, url, [], [missing]).status_code == 422
    for protected in [
        "table:0/row:0/cell:0",
        "table:0/row:1/cell:2",
        "table:0/row:2/cell:1",
        "table:0/row:2/cell:2",
    ]:
        assert not cells.get(protected, {}).get("editable")
        assert _edit(client, url, [(protected, "越权")]).status_code == 422

    response = _edit(client, url, [(address, "B"), (slot, "东库")], [missing])
    assert response.status_code == 201, response.text
    revised = response.json()
    assert revised["report"]["missing"] == []
    assert [item["source"] for item in revised["report"]["patches"]] == ["人工修订", "人工修订"]
    original = Document(BytesIO(client.get(url + "/download").content))
    assert original.tables[0].cell(1, 0).text == "货单：A"
    assert original.tables[0].cell(1, 1).text == "{{仓库}}"
    result = Document(BytesIO(client.get(revised["download_url"]).content))
    assert result.paragraphs[0].text == "固定标题"
    table = result.tables[0]
    assert table.style.name == "Table Grid"
    assert [cell.text for cell in table.rows[0].cells] == ["标签", "仓库", "公式"]
    assert table.rows[0]._tr.trPr.find(qn("w:tblHeader")) is not None
    label, value = table.cell(1, 0).paragraphs[0].runs
    assert (label.text, label.italic, value.text, value.bold) == ("货单：", True, "B", True)
    run = table.cell(1, 1).paragraphs[0].runs[0]
    assert run.text == "东库" and run.underline
    assert table.cell(1, 2)._tc.xpath(".//w:fldSimple")[0].get(qn("w:instr")) == "=1+1"
    assert table.cell(2, 0).text == "合并说明"
    assert table.cell(2, 0)._tc is table.cell(2, 1)._tc
    assert client.get(f"{base}/documents/{template}/download").content == raw

    revised_url = f"{base}/artifacts/{revised['id']}"
    response = _edit(client, revised_url, [(address, "C")])
    assert response.status_code == 201, response.text
    result = Document(BytesIO(client.get(response.json()["download_url"]).content))
    assert result.tables[0].cell(1, 0).text == "货单：C"


def test_artifact_edit_rejects_cross_workspace_access(workspace_client):
    client, store, workspace = workspace_client
    workbook = Workbook()
    workbook.active["A1"] = "{{编号}}"
    raw = _bytes(workbook)
    workbook.close()
    task, _, artifact = _filled(
        store,
        workspace,
        "登记.xlsx",
        raw,
        [("Sheet!A1", "A")],
        [{"description": "仓库", "targets": []}],
    )
    other = store.create_workspace("其他工作区")["id"]
    url = f"/api/workspaces/{other}/artifacts/{artifact}"
    assert _edit(client, url, [("Sheet!A1", "B")]).status_code == 404
    assert [item["id"] for item in store.artifacts(workspace, task)] == [artifact]


def test_competing_edits_publish_one_revision_and_clean_up_the_other(workspace_client, monkeypatch):
    client, store, workspace = workspace_client
    workbook = Workbook()
    address = "Sheet!A1"
    workbook.active["A1"] = "{{编号}}"
    raw = _bytes(workbook)
    workbook.close()
    task, _, artifact = _filled(store, workspace, "登记.xlsx", raw, [(address, "A")], [])
    url = f"/api/workspaces/{workspace}/artifacts/{artifact}"

    ready = Barrier(2)
    publish = store.save_artifact

    def publish_together(*args, **kwargs):
        ready.wait(timeout=10)
        return publish(*args, **kwargs)

    monkeypatch.setattr(store, "save_artifact", publish_together)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda value: _edit(client, url, [(address, value)]), ("B", "C")))
    accepted, rejected = sorted(responses, key=lambda response: response.status_code)
    assert (accepted.status_code, rejected.status_code) == (201, 409)
    revised = accepted.json()["id"]
    assert [item["id"] for item in store.artifacts(workspace, task)] == [revised]
    assert {path.stem for path in (store.root / workspace / "outputs").glob("*.xlsx")} == {
        artifact,
        revised,
    }


@pytest.mark.parametrize(
    ("format", "header", "body", "blank"),
    [
        ("xlsx", "汇总表!A2", "汇总表!A3", "汇总表!B3"),
        ("docx", "table:0/row:0/cell:0", "table:0/row:1/cell:0", "table:0/row:1/cell:1"),
    ],
)
def test_generated_tables_allow_revisions_without_a_template(
    workspace_client, format, header, body, blank
):
    client, store, workspace = workspace_client
    task = store.create_task(workspace, "货单 A", None)["id"]
    artifact = _tool(store, workspace, task, "generate_table").invoke(
        {
            "title": "到货清单",
            "columns": ["编号", "库房"],
            "rows": [
                {
                    "values": ["A", ""],
                    "sources": [
                        {"document_id": "task_input", "address": "request", "quote": "货单 A"}
                    ],
                }
            ],
            "format": format,
        }
    )
    assert "error" not in artifact, artifact
    store.finish_task(workspace, task, "completed")
    base = f"/api/workspaces/{workspace}/artifacts"
    url = f"{base}/{artifact['artifact_id']}"
    assert _edit(client, url, [(header, "越权")]).status_code == 422
    response = _edit(client, url, [(body, "B"), (blank, "东库")])
    assert response.status_code == 201, response.text
    revised = response.json()
    cells = _grid_cells(client.get(f"{base}/{revised['id']}").json())
    assert [cells[address]["value"] for address in (header, body, blank)] == ["编号", "B", "东库"]
