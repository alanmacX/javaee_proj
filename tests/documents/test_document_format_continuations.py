from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from folio.documents.missing import reconcile_missing
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch
from folio.tools.models import MissingItem, MissingTarget


def _continuation(tmp_path, suffix):
    if suffix == "xlsx":
        document = Workbook()
        document.active.append(["{{name}}", "{{dept}}", "{{office}}"])
        addresses = ["Sheet!A1", "Sheet!B1", "Sheet!C1"]
    else:
        document = Document()
        row = document.add_table(rows=1, cols=3).rows[0]
        for cell, text in zip(row.cells, ["{{name}}", "{{dept}}", "{{office}}"], strict=True):
            cell.text = text
        addresses = [f"table:0/row:0/cell:{column}" for column in range(3)]
    stream = BytesIO()
    document.save(stream)
    contents = stream.getvalue()
    store = Store(tmp_path / "data")
    workspace = store.create_workspace("Continuation")["id"]
    template = store.add_document(workspace, f"Input.{suffix}", "template", contents)
    first_task = store.create_task(workspace, "Name Alpha", None)["id"]
    first = DocumentTools(store, workspace, first_task).fill(
        template["id"],
        [_patch(addresses[0], "Alpha")],
        missing_items=[
            MissingItem(
                description="Dept",
                targets=[MissingTarget(address=addresses[1], placeholder="{{dept}}")],
            )
        ],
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
    return [cell.text for cell in Document(path).tables[0].rows[0].cells]


@pytest.mark.parametrize(
    ("suffix", "selection"),
    [
        ("xlsx", "omitted"),
        ("docx", "empty_binding"),
        ("xlsx", "partial_map"),
        ("docx", "replacement"),
    ],
)
def test_continuation_preserves_prior_targets_with_partial_or_empty_mapping(
    tmp_path, suffix, selection
):
    store, workspace, template, first, ops, addresses, original = _continuation(tmp_path, suffix)
    arguments = {}
    if selection == "empty_binding":
        arguments = {"missing_items": [MissingItem(description="Dept", targets=[])]}
    elif selection == "partial_map":
        arguments = {
            "missing_items": [
                MissingItem(description="Dept", targets=[]),
                MissingItem(
                    description="Other",
                    targets=[MissingTarget(address=addresses[2], placeholder="{{office}}")],
                ),
            ]
        }
    elif selection == "replacement":
        arguments = {
            "missing_items": [
                MissingItem(
                    description="Dept",
                    targets=[MissingTarget(address=addresses[2], placeholder="{{office}}")],
                )
            ]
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


@pytest.mark.parametrize("suffix", ["xlsx", "docx"])
def test_empty_missing_cannot_clear_an_unfilled_previous_field(tmp_path, suffix):
    store, workspace, template, first, ops, addresses, _ = _continuation(tmp_path, suffix)
    outputs = set((store.root / workspace / "outputs").iterdir())
    with pytest.raises(ValueError, match="仍缺少内容"):
        ops.fill(
            template["id"],
            [_patch(addresses[2], "North")],
            missing_items=[],
            base_artifact_id=first["artifact_id"],
        )
    assert store.artifacts(workspace, ops.task) == []
    assert set((store.root / workspace / "outputs").iterdir()) == outputs
    assert _values(Path(store.artifact(workspace, first["artifact_id"])["path"])) == [
        "Alpha",
        "{{dept}}",
        "{{office}}",
    ]


@pytest.mark.parametrize("suffix", ["xlsx", "docx"])
def test_completed_previous_field_can_be_removed_after_final_readback(tmp_path, suffix):
    store, workspace, template, first, ops, addresses, _ = _continuation(tmp_path, suffix)
    result = ops.fill(
        template["id"],
        [_patch(addresses[1], "Science")],
        missing_items=[],
        base_artifact_id=first["artifact_id"],
    )
    assert result["report"]["missing"] == []
    assert result["report"]["missing_targets"] == {}
    assert _values(Path(store.artifact(workspace, result["artifact_id"])["path"])) == [
        "Alpha",
        "Science",
        "{{office}}",
    ]


@pytest.mark.parametrize("suffix", ["xlsx", "docx"])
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
