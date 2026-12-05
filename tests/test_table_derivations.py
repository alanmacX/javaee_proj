import io
import json
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from pydantic import ValidationError

from folio.store import Store
from folio.tools import DocumentTools
from folio.tools.models import SummaryRow, TableRow


def _citation(quote):
    return {"document_id": "task_input", "address": "request", "quote": quote}


def _derivation():
    return {
        "operation": "sum",
        "inputs": [
            {"value": 8, "unit": "items", "sources": [_citation("8")]},
            {"value": 9, "unit": "items", "sources": [_citation("9")]},
        ],
        "output_unit": "items",
    }


def _fixture(tmp_path, format, mode):
    store = Store(tmp_path)
    workspace = store.create_workspace("Tables")["id"]
    template = None
    original = None
    if mode == "batch":
        original = io.BytesIO()
        if format == "xlsx":
            book = Workbook()
            book.active.title = "Rows"
            book.active.append(["Label", "Total"])
            book.save(original)
            book.close()
        else:
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Label"
            table.cell(0, 1).text = "Total"
            document.save(original)
        template = store.add_document(
            workspace, f"form.{format}", "template", original.getvalue()
        )["id"]
    request = "Component values: 8 items; 9 items; label Total"
    task = store.create_task(workspace, request, template)["id"]
    tools = {tool.name: tool for tool in DocumentTools(store, workspace, task).as_tools()}

    def execute(row):
        if mode == "generate":
            return tools["generate_table"].invoke({
                "title": "Arithmetic", "columns": ["Total", "Label"], "rows": [row],
                "format": format,
            })
        target = {"sheet": "Rows", "start_row": 2} if format == "xlsx" else {
            "table": 0, "start_row": 1,
        }
        return tools["fill_template"].invoke({
            "template_id": template,
            "batches": [{**target, "headers": ["Total", "Label"], "rows": [row]}],
        })

    return store, workspace, task, template, original, execute


def _row(value=17):
    return {
        "values": [value, "Total"],
        "sources": [_citation("Component values: 8 items; 9 items; label Total")],
        # JSON object keys arrive as strings; the model must normalize these to column indexes.
        "derivations": {"0": _derivation()},
    }


@pytest.mark.parametrize("format", ["xlsx", "docx"])
@pytest.mark.parametrize("mode", ["generate", "batch"])
def test_derived_table_cells_preserve_calculation_and_source_turn(tmp_path, format, mode):
    store, workspace, task, template, original, execute = _fixture(tmp_path, format, mode)
    result = execute(_row())
    assert "error" not in result, result
    artifact = store.artifact(workspace, result["artifact_id"])
    report = json.loads(artifact["report"])
    numeric = next(patch for patch in report["patches"] if patch["value"] == 17)
    text = next(patch for patch in report["patches"] if patch["value"] == "Total")
    assert numeric["data_type"] == "number"
    assert numeric["derivation"]["operation"] == "sum"
    assert "derivation" not in text
    inputs = numeric["derivation"]["inputs"]
    assert [entry["value"] for entry in inputs] == [8, 9]
    assert all(entry["sources"][0]["source_task_id"] == task for entry in inputs)
    if format == "xlsx":
        book = load_workbook(artifact["path"], data_only=True)
        try:
            address = "A3" if mode == "generate" else "B2"
            assert book.active[address].value == 17
            assert book.active[address].data_type == "n"
        finally:
            book.close()
    else:
        document = Document(artifact["path"])
        assert document.tables[0].cell(1, 0 if mode == "generate" else 1).text == "17"
    if template:
        path = Path(store.document(workspace, template)["path"])
        assert path.read_bytes() == original.getvalue()


@pytest.mark.parametrize("format", ["xlsx", "docx"])
@pytest.mark.parametrize("mode", ["generate", "batch"])
def test_row_derivations_cannot_bypass_value_or_evidence_checks(tmp_path, format, mode):
    store, workspace, task, _, _, execute = _fixture(tmp_path, format, mode)
    assert "推导结果不匹配" in execute(_row(18))["error"]
    uncited = _row()
    uncited["derivations"]["0"]["inputs"][0]["sources"] = [_citation("9")]
    assert "数值与引用原文不匹配" in execute(uncited)["error"]
    direct = _row()
    direct.pop("derivations")
    assert "数值与引用原文不匹配" in execute(direct)["error"]
    textual = _row("17")
    assert "推导仅用于数值字段" in execute(textual)["error"]
    foreign = store.create_workspace("Foreign")["id"]
    source_task = store.create_task(foreign, "8", None)["id"]
    cross_workspace = _row()
    cross_workspace["derivations"]["0"]["inputs"][0]["sources"][0]["source_task_id"] = (
        source_task
    )
    assert "未找到该任务" in execute(cross_workspace)["error"]
    assert store.artifacts(workspace, task) == []
    assert not list((tmp_path / workspace).glob("outputs/*"))


@pytest.mark.parametrize("model", [SummaryRow, TableRow])
@pytest.mark.parametrize("column", [-1, 2])
def test_row_derivation_requires_existing_zero_based_column(model, column):
    with pytest.raises(ValidationError, match="列索引"):
        model.model_validate({**_row(), "derivations": {column: _derivation()}})


@pytest.mark.parametrize("value", [None, "", "  "])
def test_batch_derivation_cannot_target_skipped_or_empty_values(value):
    with pytest.raises(ValidationError, match="不能指向空值"):
        TableRow.model_validate(_row(value))
