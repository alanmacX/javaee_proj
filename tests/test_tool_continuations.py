import io
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook

from folio.store import Store
from folio.tools import DocumentTools


def _tools(store, workspace, task):
    return {tool.name: tool for tool in DocumentTools(store, workspace, task).as_tools()}


@pytest.mark.parametrize("styled_prototype", [False, True])
def test_word_batches_continue_same_table_and_next_table(tmp_path, styled_prototype):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    document = Document()
    document.add_paragraph("Fixed heading")
    first_table = document.add_table(rows=2 if styled_prototype else 1, cols=1)
    first_table.cell(0, 0).text = "Code"
    if styled_prototype:
        first_table.cell(1, 0).paragraphs[0].add_run("{{code}}").bold = True
    document.add_table(rows=1, cols=1).cell(0, 0).text = "Label"
    source = io.BytesIO()
    document.save(source)
    template = store.add_document(workspace, "form.docx", "template", source.getvalue())
    other = store.add_document(workspace, "other.docx", "template", source.getvalue())
    task = store.create_task(workspace, "Codes A B; label C", template["id"])["id"]
    fill = _tools(store, workspace, task)["fill_template"]
    quote = {"document_id": "task_input", "address": "request", "quote": "Codes A B; label C"}

    def batch(table, start, header, value):
        return {
            "table": table,
            "start_row": start,
            "headers": [header],
            "rows": [{"values": [value], "sources": [quote]}],
        }

    result = fill.invoke({"template_id": template["id"], "batches": [batch(0, 1, "Code", "A")]})
    first_id = result["artifact_id"]
    prior_path = Path(store.artifact(workspace, first_id)["path"])
    before = prior_path.read_bytes()
    continuation = {
        "base_artifact_id": first_id,
        "batches": [batch(0, 2, "Code", "B"), batch(1, 1, "Label", "C")],
    }
    assert "同一模板" in fill.invoke({"template_id": other["id"], **continuation})["error"]
    assert [item["id"] for item in store.artifacts(workspace, task)] == [first_id]

    final = fill.invoke({"template_id": template["id"], **continuation})
    assert [item["id"] for item in store.artifacts(workspace, task)] == [final["artifact_id"]]
    output = store.artifact(workspace, final["artifact_id"])
    filled = Document(output["path"])
    assert filled.paragraphs[0].text == "Fixed heading"
    assert [row.cells[0].text for row in filled.tables[0].rows] == ["Code", "A", "B"]
    assert [row.cells[0].text for row in filled.tables[1].rows] == ["Label", "C"]
    if styled_prototype:
        assert filled.tables[0].cell(2, 0).paragraphs[0].runs[0].bold
    assert prior_path.read_bytes() == before
    assert Path(store.document(workspace, template["id"])["path"]).read_bytes() == source.getvalue()
    page = _tools(store, workspace, task)["read_document"].invoke(
        {"document_id": final["artifact_id"], "kind": "artifact", "include_structure": True}
    )
    assert page["structure"]["tables"][0]["data_rows"] == 2
    assert [patch["value"] for patch in page["report"]["patches"]] == ["A", "B", "C"]


def _workbook(compact, *, extra_sheet=False):
    book = Workbook()
    sheet = book.active
    sheet.title = "Records"
    for row in range(1, 155):
        sheet.cell(row, 1, f"Record {row}")
        if compact:
            sheet.cell(row, 16, "Other column")
    sheet["B154"] = "Neighboring cell"
    if extra_sheet:
        book.create_sheet("Empty")
    source = io.BytesIO()
    book.save(source)
    book.close()
    return source.getvalue()


def _extraction(document_id, address, quote):
    return {
        "fields": [
            {
                "address": "Entry",
                "value": quote,
                "sources": [{"document_id": document_id, "address": address, "quote": quote}],
            }
        ]
    }


@pytest.mark.parametrize("compact", [False, True])
def test_bare_excel_cell_is_verified_and_saved_with_the_indexed_address(tmp_path, compact):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    doc = store.add_document(workspace, "records.xlsx", "source", _workbook(compact))
    task = store.create_task(workspace, "Extract entry", None)["id"]
    extract = _tools(store, workspace, task)["save_extraction"]

    wrong_address = extract.invoke(_extraction(doc["id"], "Z154", "Record 154"))["error"]
    assert "引用地址不存在" in wrong_address and "工作表名!A1" in wrong_address
    wrong_quote = extract.invoke(_extraction(doc["id"], "A154", "Neighboring cell"))["error"]
    assert "原文片段不在该地址中" in wrong_quote and "Record 154" in wrong_quote
    assert store.extractions(workspace) == []

    result = extract.invoke(_extraction(doc["id"], "A154", "Record 154"))
    assert result["saved_records"] == 1
    expected = "Records!A154:P154" if compact else "Records!A154"
    assert store.extractions(workspace)[0]["address"] == expected


def test_bare_excel_cell_requires_one_worksheet_even_if_other_sheets_are_empty(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    doc = store.add_document(
        workspace, "records.xlsx", "source", _workbook(False, extra_sheet=True)
    )
    task = store.create_task(workspace, "Extract entry", None)["id"]
    extract = _tools(store, workspace, task)["save_extraction"]
    assert "引用地址不存在" in extract.invoke(_extraction(doc["id"], "A154", "Record 154"))["error"]
    assert (
        extract.invoke(_extraction(doc["id"], "Records!A154", "Record 154"))["saved_records"] == 1
    )


@pytest.mark.parametrize("limit,read_count,search_count", [(-5, 1, 1), (500, 100, 50)])
def test_read_and_search_limits_are_clamped(tmp_path, limit, read_count, search_count):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    text = "\n".join(f"Entry {i}" for i in range(125)).encode()
    doc = store.add_document(workspace, "entries.md", "source", text)
    task = store.create_task(workspace, "Read entries", None)["id"]
    tools = _tools(store, workspace, task)
    read = tools["read_document"]
    page = read.invoke({"document_id": doc["id"], "limit": limit})
    assert len(page["blocks"]) == read_count
    assert read.invoke({"document_id": doc["id"], "offset": -1, "limit": limit})["error"]
    output = tools["edit_document"].invoke(
        {"document_id": doc["id"], "old": "Entry", "new": "Item"}
    )
    artifact = read.invoke(
        {"document_id": output["artifact_id"], "kind": "artifact", "limit": limit}
    )
    assert len(artifact["blocks"]) == read_count
    assert (
        len(tools["search_sources"].invoke({"queries": ["Entry"], "limit": limit})) == search_count
    )
