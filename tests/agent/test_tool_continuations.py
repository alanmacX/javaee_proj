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
    tools = _tools(store, workspace, task)
    fill = tools["fill_template"]
    read = tools["read_document"]
    quote = {"document_id": "task_input", "address": "request", "quote": "Codes A B; label C"}
    template_structure = read.invoke({"document_id": template["id"], "include_structure": True})
    template_tables = template_structure["structure"]["tables"]
    assert [table["header_row"] for table in template_tables] == [0, 0]
    assert [table["next_row"] for table in template_tables] == [1, 1]
    assert [table["row_index_base"] for table in template_tables] == [0, 0]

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
    assert "同一待填表格" in fill.invoke({"template_id": other["id"], **continuation})["error"]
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
    artifact_read = {
        "document_id": final["artifact_id"],
        "kind": "artifact",
        "include_structure": True,
    }
    page = read.invoke(artifact_read)
    assert page["structure"]["tables"][0]["data_rows"] == 2
    assert [table["next_row"] for table in page["structure"]["tables"]] == [3, 2]
    assert [patch["value"] for patch in page["report"]["patches"]] == ["A", "B", "C"]
    with store.connect() as conn:
        conn.execute("DELETE FROM documents WHERE id=?", (template["id"],))
    tables = read.invoke(artifact_read)["structure"]["tables"]
    assert [table["header_row"] for table in tables] == [0, 0]
    assert [table["next_row"] for table in tables] == [None, None]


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
    assert store.extractions(workspace) == []
    store.finish_task(workspace, task, "completed")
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


@pytest.mark.parametrize("mode", ["text", "cell", "compact"])
@pytest.mark.parametrize("indexed", [True, False])
def test_search_hit_offset_opens_the_same_block(tmp_path, monkeypatch, mode, indexed):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    marker = "Unique target marker"
    if mode == "text":
        name = "notes.txt"
        raw = f"Introduction\n\n{marker}".encode()
        expected = {"address": "line:2/offset:0", "offset": 2}
    else:
        name = "records.xlsx"
        book = Workbook()
        book.active["A1"] = "Overview"
        sheet = book.create_sheet("Shelf!West")
        for row in range(1, 131):
            sheet.cell(row, 1, f"Record {row}")
        if mode == "compact":
            sheet["P130"] = marker
            expected = {"address": "Shelf!West!A130:P130", "offset": 130}
        else:
            sheet["D130"] = marker
            expected = {"address": "Shelf!West!D130", "offset": 520}
        expected.update(sheet=sheet.title, row=130)
        buffer = io.BytesIO()
        book.save(buffer)
        book.close()
        raw = buffer.getvalue()
    document = store.add_document(workspace, name, "source", raw)
    task = store.create_task(workspace, "Locate an entry", None)["id"]
    if not indexed:
        monkeypatch.setattr(store, "search_sources", lambda *_: [])
    tools = _tools(store, workspace, task)
    hits = tools["search_sources"].invoke({"queries": [marker]})
    assert {key: hits[0][key] for key in expected} == expected
    for hit in hits:
        assert hit["document_id"] == document["id"]
        page = tools["read_document"].invoke(
            {"document_id": hit["document_id"], "offset": hit["offset"], "limit": 1}
        )
        assert [{key: block[key] for key in ("address", "text")} for block in page["blocks"]] == [
            {"address": hit["address"], "text": hit["text"]}
        ]
