import json
import re
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from folio.api import create_app
from folio.config import Settings
from folio.documents.docx_write import write_docx
from folio.documents.markdown_read import read_markdown
from folio.documents.missing import normalize_missing_targets
from folio.documents.xlsx_write import write_xlsx


@pytest.fixture
def client_workspace(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "data", api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Review")["id"]
        yield client, store, workspace


def _artifact(store, workspace, document, suffix, patches, missing, targets=None, *, legacy=False):
    stream = BytesIO()
    document.save(stream)
    template = store.add_document(workspace, f"Input.{suffix}", "template", stream.getvalue())
    task = store.create_task(workspace, "Alice is the contact", template["id"])["id"]
    source = Path(store.document(workspace, template["id"], with_blocks=False)["path"])
    target = source.parent / f"artifact-{task}.{suffix}"
    writer = write_xlsx if suffix == "xlsx" else write_docx
    written, _ = writer(source, target, patches, (), original=source)
    report = {
        "kind": "template_fill",
        "template_id": template["id"],
        "patches": written,
        "missing": missing,
    }
    if not legacy:
        report.update(
            missing_targets_version=2,
            missing_targets=normalize_missing_targets(target, missing, targets),
        )
    store.save_artifact(workspace, task, task, target, report, f"Result.{suffix}")
    store.finish_task(workspace, task, "completed")
    return f"/api/workspaces/{workspace}/artifacts/{task}", target, report, source


def _cache(path, values):
    with ZipFile(path) as archive:
        members = [(info, archive.read(info.filename)) for info in archive.infolist()]
    with ZipFile(path, "w") as archive:
        for info, data in members:
            if info.filename == "xl/worksheets/sheet1.xml":
                for address, value in values.items():
                    pattern = rf'<c\b[^>]*r="{address}"[^>]*>.*?</c>'.encode()

                    def replace(match):
                        xml = re.sub(rb"<v>.*?</v>|<v\s*/>", b"", match[0])
                        return xml[:-4] + f"<v>{value}</v></c>".encode()

                    data = re.sub(pattern, replace, data)
            archive.writestr(info, data)


@pytest.mark.parametrize("function", ["SUMIF", "AVERAGEIF"])
def test_implicit_range_and_downstream_caches_are_not_downloaded(client_workspace, function):
    client, store, workspace = client_workspace
    book = Workbook()
    sheet = book.active
    for row, value in enumerate((10, "{{amount}}", 30), 1):
        sheet.cell(row, 1, 1)
        sheet.cell(row, 2, value)
    sheet["C1"] = f"={function}(A1:A3,1,B1)"
    sheet["D1"] = "=C1*2"
    url, path, _, source = _artifact(
        store,
        workspace,
        book,
        "xlsx",
        [
            {"address": "Sheet!B2", "value": 0, "data_type": "number"},
        ],
        [],
    )
    original = source.read_bytes()
    cached = 40 if function == "SUMIF" else 40 / 3
    _cache(path, {"C1": cached, "D1": cached * 2})
    old = client.get(url + "/download").content
    response = client.post(url + "/edit", json={"edits": [{"address": "Sheet!B2", "value": 20}]})
    assert response.status_code == 201, response.text
    result = load_workbook(
        BytesIO(client.get(response.json()["download_url"]).content), data_only=True
    )
    assert result.active["B2"].value == 20
    assert result.active["C1"].value is None
    assert result.active["D1"].value is None
    assert sum(result.active.cell(row, 2).value for row in range(1, 4)) == 60
    result.close()
    assert client.get(url + "/download").content == old
    assert source.read_bytes() == original


def test_array_followers_and_transitive_dependents_drop_old_cached_values(client_workspace):
    client, store, workspace = client_workspace
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "{{count}}"
    sheet["B1"] = ArrayFormula("B1:B2", "=A1*{1;1}")
    sheet["B2"] = 1
    sheet["C1"], sheet["D1"] = "=B2", "=C1*2"
    url, path, _, _ = _artifact(
        store,
        workspace,
        book,
        "xlsx",
        [
            {"address": "Sheet!A1", "value": 1, "data_type": "number"},
        ],
        [],
    )
    _cache(path, {"B1": 1, "B2": 1, "C1": 1, "D1": 2})
    response = client.post(url + "/edit", json={"edits": [{"address": "Sheet!A1", "value": 7}]})
    assert response.status_code == 201, response.text
    data = client.get(response.json()["download_url"]).content
    result = load_workbook(BytesIO(data), data_only=True)
    assert result.active["A1"].value == 7
    assert all(result.active[address].value is None for address in ("B1", "B2", "C1", "D1"))
    result.close()
    formulas = load_workbook(BytesIO(data))
    assert formulas.active["B1"].value.ref == "B1:B2"
    assert formulas.active["C1"].value == "=B2"
    formulas.close()


def _form(suffix, text):
    if suffix == "xlsx":
        document = Workbook()
        document.active["A1"] = text
        return document, "Sheet!A1"
    document = Document()
    document.add_table(rows=1, cols=1).cell(0, 0).text = text
    return document, "table:0/row:0/cell:0"


def _download_text(client, url, suffix):
    data = client.get(url).content
    if suffix == "xlsx":
        result = load_workbook(BytesIO(data))
        text = result.active["A1"].value
        result.close()
        return text
    return Document(BytesIO(data)).tables[0].cell(0, 0).text


@pytest.mark.parametrize("suffix", ["xlsx", "docx"])
def test_single_brace_placeholder_cannot_close_before_actual_fill(client_workspace, suffix):
    client, store, workspace = client_workspace
    document, address = _form(suffix, "Dept: {office}")
    item = f"Department ({address})"
    url, _, _, original = _artifact(store, workspace, document, suffix, [], [item], legacy=True)
    original_bytes = original.read_bytes()
    response = client.post(url + "/edit", json={"resolved_missing": [item]})
    assert response.status_code == 422, response.text
    assert _download_text(client, url + "/download", suffix) == "Dept: {office}"
    response = client.post(
        url + "/edit",
        json={
            "edits": [{"address": address, "placeholder": "{office}", "value": "Research"}],
            "resolved_missing": [item],
        },
    )
    assert response.status_code == 201, response.text
    assert not response.json()["report"]["missing"]
    assert _download_text(client, response.json()["download_url"], suffix) == "Dept: Research"
    assert original.read_bytes() == original_bytes


@pytest.mark.parametrize("suffix", ["xlsx", "docx"])
def test_unfilled_slot_is_editable_without_changing_completed_slot_or_citation(
    client_workspace, suffix
):
    client, store, workspace = client_workspace
    document, address = _form(suffix, "Name: {{name}}; Office: {{office}}")
    item = "Department"
    citations = [{"document_id": "task_input", "address": "request", "quote": "Alice"}]
    url, _, report, original = _artifact(
        store,
        workspace,
        document,
        suffix,
        [
            {"address": address, "placeholder": "{{name}}", "value": "Alice", "sources": citations},
        ],
        [item],
        {item: [{"address": address, "placeholder": "{{office}}"}]},
    )
    original_bytes = original.read_bytes()
    preview = client.get(url).json()
    cell = next(
        cell
        for grid in preview["grids"]
        for row in grid["rows"]
        for cell in row["cells"]
        if cell["address"] == address
    )
    slots = {slot["placeholder"]: slot for slot in cell["edit_slots"]}
    assert not slots["{{name}}"]["pending"]
    assert slots["{{office}}"]["pending"]
    assert slots["{{office}}"]["edit_value"] == ""
    response = client.post(
        url + "/edit",
        json={
            "edits": [{"address": address, "placeholder": "{{office}}", "value": "Research"}],
            "resolved_missing": [item],
        },
    )
    assert response.status_code == 201, response.text
    revised = response.json()
    assert revised["report"]["patches"][0] == report["patches"][0]
    assert revised["report"]["patches"][1]["source"] == "人工修订"
    assert revised["report"]["patches"][1]["sources"] == []
    assert not revised["report"]["missing"]
    assert (
        _download_text(client, revised["download_url"], suffix) == "Name: Alice; Office: Research"
    )
    assert _download_text(client, url + "/download", suffix) == "Name: Alice; Office: {{office}}"
    assert original.read_bytes() == original_bytes


def test_course_code_is_not_an_address_even_with_old_inferred_target(client_workspace):
    client, store, workspace = client_workspace
    document, _ = _form("xlsx", "Name: {{name}}")
    item = "补充课程 CS101 的任课教师"
    url, _, report, _ = _artifact(store, workspace, document, "xlsx", [], [item], legacy=True)
    artifact_id = url.rsplit("/", 1)[-1]
    report["missing_targets"] = {item: ["Sheet!CS101"]}
    with store.connect() as connection:
        connection.execute(
            "UPDATE artifacts SET report=? WHERE workspace=? AND id=?",
            (json.dumps(report), workspace, artifact_id),
        )
    preview = client.get(url).json()
    assert item not in preview.get("missing_addresses", {})
    response = client.post(url + "/edit", json={"resolved_missing": [item]})
    assert response.status_code == 201, response.text
    assert not response.json()["report"]["missing"]


def test_markdown_atx_hashes_preserve_heading_content(tmp_path):
    source = tmp_path / "headings.md"
    source.write_text(
        "# C#\n## C###\n### C# ###\n#### Title ## suffix\n##### Empty ###\n", encoding="utf-8"
    )
    blocks = {}
    read_markdown(source, lambda address, text: blocks.update({address: text}))
    assert list(blocks.values()) == ["C#", "C###", "C#", "Title ## suffix", "Empty"]


@pytest.mark.parametrize("suffix", ["xlsx", "docx"])
def test_structured_targets_resolve_only_the_selected_field(client_workspace, suffix):
    client, store, workspace = client_workspace
    document, address = _form(suffix, "Name: {{name}}; Office: {{office}}")
    targets = {
        "Name": [{"address": address, "placeholder": "{{name}}"}],
        "Office": [{"address": address, "placeholder": "{{office}}"}],
    }
    url, _, _, _ = _artifact(
        store,
        workspace,
        document,
        suffix,
        [
            {"address": address, "placeholder": "{{name}}", "value": "Alice", "sources": []},
        ],
        list(targets),
        targets,
    )
    response = client.post(url + "/edit", json={"resolved_missing": ["Name"]})
    assert response.status_code == 201, response.text
    assert response.json()["report"]["missing"] == ["Office"]
    assert response.json()["report"]["missing_targets"] == {"Office": targets["Office"]}
    newest = f"/api/workspaces/{workspace}/artifacts/{response.json()['id']}"
    rejected = client.post(newest + "/edit", json={"resolved_missing": ["Office"]})
    assert rejected.status_code == 422
    assert _download_text(client, response.json()["download_url"], suffix).endswith("{{office}}")


def test_explicit_targets_and_marked_legacy_coordinates_are_validated(tmp_path):
    document, _ = _form("xlsx", "Name: {{name}}")
    path = tmp_path / "target.xlsx"
    document.save(path)
    labels = ["Course CS101", "Cell (A1)", "A1"]
    targets = normalize_missing_targets(path, labels)
    assert targets["Course CS101"] == []
    assert targets["Cell (A1)"] == [{"address": "Sheet!A1"}]
    assert targets["A1"] == [{"address": "Sheet!A1"}]
    targets = normalize_missing_targets(path, labels, {"Course CS101": [{"address": "Sheet!A1"}]})
    assert targets["Course CS101"] == [{"address": "Sheet!A1"}]
    assert targets["A1"] == []
    with pytest.raises(ValueError, match="名称"):
        normalize_missing_targets(path, labels, {"not a missing item": []})
    with pytest.raises(ValueError, match="不存在"):
        normalize_missing_targets(path, labels, {"A1": [{"address": "Other!A1"}]})
    with pytest.raises(ValueError, match="格式错误"):
        normalize_missing_targets(path, labels, {"A1": [{"address": "CS101"}]})
