from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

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


def _artifact(store, workspace, document, suffix, patches, missing, targets=None):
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
        "missing_targets_version": 2,
        "missing_targets": normalize_missing_targets(target, missing, targets),
    }
    store.save_artifact(workspace, task, task, target, report, f"Result.{suffix}")
    store.finish_task(workspace, task, "completed")
    return f"/api/workspaces/{workspace}/artifacts/{task}", target, report, source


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
    item = "Department"
    url, _, _, original = _artifact(
        store,
        workspace,
        document,
        suffix,
        [],
        [item],
        {item: [{"address": address, "placeholder": "{office}"}]},
    )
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
        [{"address": address, "placeholder": "{{name}}", "value": "Alice", "sources": citations}],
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
        [{"address": address, "placeholder": "{{name}}", "value": "Alice", "sources": []}],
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


def test_explicit_targets_are_validated(tmp_path):
    document, _ = _form("xlsx", "Name: {{name}}")
    path = tmp_path / "target.xlsx"
    document.save(path)
    labels = ["Course CS101", "A1"]
    targets = normalize_missing_targets(path, labels, {"Course CS101": [{"address": "Sheet!A1"}]})
    assert targets["Course CS101"] == [{"address": "Sheet!A1"}]
    assert targets["A1"] == []
    with pytest.raises(ValueError, match="名称"):
        normalize_missing_targets(path, labels, {"not a missing item": []})
    with pytest.raises(ValueError, match="不存在"):
        normalize_missing_targets(path, labels, {"A1": [{"address": "Other!A1"}]})
    with pytest.raises(ValueError, match="格式错误"):
        normalize_missing_targets(path, labels, {"A1": [{"address": "CS101"}]})
