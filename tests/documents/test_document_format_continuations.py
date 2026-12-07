import json
from io import BytesIO
from pathlib import Path

import pytest
from documents.test_document_missing_targets import _artifact, _cache
from documents.test_document_missing_targets import client_workspace as client_workspace
from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.workbook.defined_name import DefinedName

from folio.documents.missing import reconcile_missing
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch


def _continuation(tmp_path, suffix):
    if suffix == "xlsx":
        document = Workbook()
        document.active.append(["{{name}}", "{{dept}}", "{{office}}"])
        addresses = ["Sheet!A1", "Sheet!B1", "Sheet!C1"]
    elif suffix == "docx":
        document = Document()
        row = document.add_table(rows=1, cols=3).rows[0]
        for cell, text in zip(row.cells, ["{{name}}", "{{dept}}", "{{office}}"], strict=True):
            cell.text = text
        addresses = [f"table:0/row:0/cell:{column}" for column in range(3)]
    else:
        document = None
        addresses = [f"line:{row}/offset:0" for row in range(3)]
    if document is not None:
        stream = BytesIO()
        document.save(stream)
        contents = stream.getvalue()
    else:
        contents = b"Name: {{name}}\r\nDept: {{dept}}\r\nOffice: {{office}}\r\n"
    store = Store(tmp_path / "data")
    workspace = store.create_workspace("Continuation")["id"]
    template = store.add_document(workspace, f"Input.{suffix}", "source", contents)
    first_task = store.create_task(workspace, "Name Alpha", None)["id"]
    first = DocumentTools(store, workspace, first_task).fill(
        template["id"],
        [_patch(addresses[0], "Alpha")],
        missing=["Dept"],
        missing_targets={"Dept": [{"address": addresses[1], "placeholder": "{{dept}}"}]},
    )
    store.finish_task(workspace, first_task, "completed")
    second_task = store.create_task(workspace, "Dept Science; Office North", None)["id"]
    ops = DocumentTools(store, workspace, second_task)
    return store, workspace, template, first, ops, addresses, contents


def _patch(address, value):
    return Patch(
        address=address,
        value=value,
        sources=[
            Citation(document_id="task_input", address="request", quote=value),
        ],
    )


def _values(path):
    if path.suffix == ".xlsx":
        workbook = load_workbook(path)
        values = [workbook.active.cell(1, col).value for col in range(1, 4)]
        workbook.close()
        return values
    if path.suffix == ".docx":
        return [cell.text for cell in Document(path).tables[0].rows[0].cells]
    return [line.partition(": ")[2] for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("suffix", "selection"),
    [
        ("xlsx", "omitted"),
        ("docx", "empty_map"),
        ("txt", "empty_binding"),
        ("md", "partial_map"),
        ("xlsx", "replacement"),
    ],
)
def test_continuation_preserves_prior_targets_with_partial_or_empty_mapping(
    tmp_path, suffix, selection
):
    store, workspace, template, first, ops, addresses, original = _continuation(tmp_path, suffix)
    arguments = {}
    if selection == "empty_map":
        arguments = {"missing_targets": {}}
    elif selection == "empty_binding":
        arguments = {"missing": ["Dept"], "missing_targets": {"Dept": []}}
    elif selection == "partial_map":
        arguments = {
            "missing": ["Dept", "Other"],
            "missing_targets": {
                "Other": [{"address": addresses[2], "placeholder": "{{office}}"}],
            },
        }
    elif selection == "replacement":
        arguments = {
            "missing_targets": {
                "Dept": [{"address": addresses[2], "placeholder": "{{office}}"}],
            }
        }
    result = ops.fill(
        template["id"],
        [_patch(addresses[2], "North")],
        base_artifact_id=first["artifact_id"],
        **arguments,
    )
    assert all(
        target in result["report"]["missing_targets"]["Dept"]
        for target in first["report"]["missing_targets"]["Dept"]
    )
    assert "Dept" in result["report"]["missing"]
    path = Path(store.artifact(workspace, result["artifact_id"])["path"])
    assert _values(path) == ["Alpha", "{{dept}}", "North"]
    assert (
        Path(store.document(workspace, template["id"], with_blocks=False)["path"]).read_bytes()
        == original
    )
    with pytest.raises(ValueError, match="仍缺少内容"):
        reconcile_missing(
            path,
            result["report"],
            original=Path(store.document(workspace, template["id"], with_blocks=False)["path"]),
            prior=result["report"],
            resolved=["Dept"],
        )


@pytest.mark.parametrize(
    ("suffix", "targets"),
    [
        ("xlsx", None),
        ("docx", {}),
        ("txt", {"Dept": []}),
        ("md", None),
    ],
)
def test_empty_missing_cannot_clear_an_unfilled_previous_field(tmp_path, suffix, targets):
    store, workspace, template, first, ops, addresses, _ = _continuation(tmp_path, suffix)
    outputs = set((store.root / workspace / "outputs").iterdir())
    with pytest.raises(ValueError, match="仍缺少内容|名称"):
        ops.fill(
            template["id"],
            [_patch(addresses[2], "North")],
            missing=[],
            missing_targets=targets,
            base_artifact_id=first["artifact_id"],
        )
    assert store.artifacts(workspace, ops.task) == []
    assert set((store.root / workspace / "outputs").iterdir()) == outputs
    assert _values(Path(store.artifact(workspace, first["artifact_id"])["path"])) == [
        "Alpha",
        "{{dept}}",
        "{{office}}",
    ]


@pytest.mark.parametrize("suffix", ["xlsx", "docx", "txt"])
def test_completed_previous_field_can_be_removed_after_final_readback(tmp_path, suffix):
    store, workspace, template, first, ops, addresses, _ = _continuation(tmp_path, suffix)
    result = ops.fill(
        template["id"],
        [_patch(addresses[1], "Science")],
        missing=[],
        base_artifact_id=first["artifact_id"],
    )
    assert result["report"]["missing"] == []
    assert result["report"]["missing_targets"] == {}
    assert _values(Path(store.artifact(workspace, result["artifact_id"])["path"])) == [
        "Alpha",
        "Science",
        "{{office}}",
    ]


@pytest.mark.parametrize("suffix", ["xlsx", "docx", "txt"])
def test_reported_value_alone_cannot_resolve_a_target_not_written_in_the_file(tmp_path, suffix):
    store, workspace, template, first, _, addresses, _ = _continuation(tmp_path, suffix)
    report = {
        **first["report"],
        "patches": [
            *first["report"]["patches"],
            {
                "address": addresses[1],
                "value": "Science",
                "placeholder": "{{dept}}",
                "data_type": "text",
            },
        ],
    }
    path = Path(store.artifact(workspace, first["artifact_id"])["path"])
    original = Path(store.document(workspace, template["id"], with_blocks=False)["path"])
    with pytest.raises(ValueError, match="仍缺少内容|不一致"):
        reconcile_missing(path, report, original=original, prior=first["report"], missing=[])


@pytest.mark.parametrize("reference", ["ytd1", "XFE1", "A1048577"])
def test_named_or_out_of_grid_formula_caches_and_downstream_are_invalidated(
    client_workspace, reference
):
    client, store, workspace = client_workspace
    workbook = Workbook()
    sheet = workbook.active
    sheet["B2"] = "{{amount}}"
    workbook.defined_names.add(DefinedName("YTD1", attr_text="Sheet!$B$2"))
    sheet["C2"], sheet["D2"] = f"=SUM({reference})", "=C2+1"
    url, path, _, source = _artifact(
        store,
        workspace,
        workbook,
        "xlsx",
        [
            {"address": "Sheet!B2", "value": 0, "data_type": "number"},
        ],
        [],
    )
    original = source.read_bytes()
    _cache(path, {"C2": 0, "D2": 1})
    response = client.post(url + "/edit", json={"edits": [{"address": "Sheet!B2", "value": 20}]})
    assert response.status_code == 201, response.text
    data = client.get(response.json()["download_url"]).content
    values = load_workbook(BytesIO(data), data_only=True)
    assert values.active["B2"].value == 20
    assert values.active["C2"].value is None and values.active["D2"].value is None
    values.close()
    formulas = load_workbook(BytesIO(data))
    assert formulas.active["C2"].value == f"=SUM({reference})"
    assert formulas.defined_names["YTD1"].attr_text == "Sheet!$B$2"
    formulas.close()
    assert source.read_bytes() == original


@pytest.mark.parametrize("suffix", ["xlsx", "docx"])
def test_unlocated_legacy_targets_upgrade_to_previewable_manual_items(client_workspace, suffix):
    client, store, workspace = client_workspace
    if suffix == "xlsx":
        document = Workbook()
        document.active["A1"] = "{{name}}"
        address, item = "Sheet!A1", "Office (Other!B2)"
    else:
        document = Document()
        document.add_paragraph("{{name}}")
        address, item = "paragraph:0", "Office (paragraph:unknown)"
    url, _, _, _ = _artifact(
        store,
        workspace,
        document,
        suffix,
        [
            {"address": address, "value": "Alice", "placeholder": "{{name}}"},
        ],
        [item],
        legacy=True,
    )
    original_preview = client.get(url)
    assert original_preview.status_code == 200
    assert item in original_preview.json()["missing_unlocated"]
    response = client.post(url + "/edit", json={"edits": [{"address": address, "value": "Beth"}]})
    assert response.status_code == 201, response.text
    revised = response.json()
    assert revised["report"]["missing_targets"][item] == []
    assert item in revised["report"]["missing_unlocated"]
    next_url = f"/api/workspaces/{workspace}/artifacts/{revised['id']}"
    assert client.get(next_url).status_code == 200
    assert client.get(revised["download_url"]).status_code == 200
    artifact = store.artifact(workspace, revised["id"])
    with pytest.raises(ValueError, match="尚未定位"):
        reconcile_missing(
            Path(artifact["path"]),
            json.loads(artifact["report"]),
            prior=revised["report"],
            missing=[],
        )
    confirmed = client.post(next_url + "/edit", json={"resolved_missing": [item]})
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["report"]["missing"] == []
