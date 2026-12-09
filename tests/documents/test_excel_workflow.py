import io
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import Workbook, load_workbook
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.store import Store
from folio.tools import DocumentTools


def test_word_table_batches_use_explicit_workbook_coordinates(tmp_path):
    form = io.BytesIO()
    word = Document()
    for group, note in [("东库", ""), ("西库", "。列的排列和东库一致")]:
        word.add_paragraph(f"2026年1月3日08:00的{group}库存{note}")
        table = word.add_table(rows=2, cols=3)
        for cell, name in zip(table.rows[0].cells, ["库房", "物料", "件数"], strict=True):
            cell.text = name
    word.save(form)
    source_file = io.BytesIO()
    book = Workbook()
    sheet = book.active
    sheet.append(["时间", "库房", "物料", "件数"])
    sheet.append(["2026-01-03 08:00", "东库", "长螺栓", 21])
    sheet.append(["2026-01-03 08:00", "东库", "短螺栓", 12])
    sheet.append(["2026-01-03 08:00", "西库", "垫片", 32])
    sheet.append(["2026-01-03 09:00", "西库", "垫片", 2])
    book.save(source_file)
    book.close()
    model = ScriptedModel(model="deepseek-flash", api_key="test")
    with TestClient(create_app(Settings(data_dir=tmp_path), model=model)) as client:
        workspace = client.post("/api/workspaces", json={"name": "test"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        template_doc = client.post(
            base + "/documents", files={"file": ("库存登记.docx", form.getvalue())}
        ).json()
        source = client.post(
            base + "/documents", files={"file": ("库存明细.xlsx", source_file.getvalue())}
        ).json()
        batches = [
            {
                "table": table_index,
                "start_row": 1,
                "headers": ["库房", "物料", "件数"],
                "source": {
                    "document_id": source["id"],
                    "sheet": "Sheet",
                    "start_row": start,
                    "end_row": end,
                    "columns": ["B", "C", "D"],
                },
            }
            for table_index, start, end in [(0, 2, 3), (1, 4, 4)]
        ]
        model.responses = [
            call(
                "read_document", {"document_id": template_doc["id"], "include_structure": True}, 1
            ),
            call("fill_template", {"template_id": template_doc["id"], "batches": batches}, 2),
            AIMessage(content="登记表已填写。"),
        ]
        task = client.post(base + "/tasks", json={"instruction": "帮我填一下库存登记.docx"}).json()
        assert task["template_id"] is None
        result = wait_task(client, base, task["id"])
        assert result["status"] == "completed"
        assert model.calls == 3
        assert len(result["artifacts"]) == 1
        artifact = result["artifacts"][0]
        patches = artifact["report"]["patches"]
        assert len(patches) == 9
        assert all(patch["sources"][0]["document_id"] == source["id"] for patch in patches)
        filled = Document(io.BytesIO(client.get(artifact["download_url"]).content))
        assert [c.text for c in filled.tables[0].rows[2].cells] == ["东库", "短螺栓", "12"]
        assert [c.text for c in filled.tables[1].rows[1].cells] == ["西库", "垫片", "32"]


def _save_book(book):
    buffer = io.BytesIO()
    book.save(buffer)
    book.close()
    return buffer.getvalue()


def test_fill_template_appends_more_than_100_rows_to_an_immutable_copy(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    headers = ["Code", "Name", "Count", "Active", "Text"]
    target = Workbook()
    target.active.title = "Entries"
    target.active.append(headers)
    target.active["A2"].number_format = "@"
    protected = target.create_sheet("Protected")
    protected["A1"] = "Merged label"
    protected.merge_cells("A1:B1")
    protected["A2"] = "=SUM(2,3)"
    original_bytes = _save_book(target)
    template_doc = store.add_document(workspace, "entries.xlsx", "template", original_bytes)
    source = Workbook()
    source.active.title = "Records"
    source.active.append(headers)
    expected = [(f"{i:05}", f"Entry {i}", i, i % 2 == 0, f"=literal-{i}") for i in range(1, 136)]
    for row in expected:
        source.active.append(row)
        source.active.cell(source.active.max_row, 5).data_type = "s"
        source.active.cell(source.active.max_row, 16, "Outside mapping")
    data = store.add_document(workspace, "records.xlsx", "source", _save_book(source))
    conversation = store.create_conversation(workspace, "Work")["id"]
    task = store.create_task(workspace, "Fill entries.", template_doc["id"], conversation)
    tools = {tool.name: tool for tool in DocumentTools(store, workspace, task["id"]).as_tools()}
    read = tools["read_document"]
    fill = tools["fill_template"]
    structure = read.invoke({"document_id": template_doc["id"], "include_structure": True})
    entry_sheet, protected_sheet = structure["structure"]["sheets"]
    assert entry_sheet["header_row"] == entry_sheet["row_index_base"] == 1
    assert entry_sheet["append_start"] == entry_sheet["next_row"] == 2
    assert protected_sheet["next_row"] is None

    def batch(start, end):
        return {
            "sheet": "Entries",
            "start_row": start,
            "headers": headers,
            "source": {
                "document_id": data["id"],
                "sheet": "Records",
                "start_row": start,
                "end_row": end,
                "columns": ["A", "B", "C", "D", "E"],
            },
        }

    first = fill.invoke({"template_id": template_doc["id"], "batches": [batch(2, 46)]})
    assert first["validation"]["append_start"] == {"Entries": 47}
    first_object = store.artifact(workspace, first["artifact_id"])
    first_path = Path(first_object["path"])
    first_bytes = first_path.read_bytes()
    store.finish_task(workspace, task["id"], "completed")

    next_task = store.create_task(workspace, "Continue entries.", None, conversation)
    operations = DocumentTools(store, workspace, next_task["id"])
    assert (
        operations.task_context(template_doc["id"], conversation)["recent_outputs"][0]["id"]
        == first["artifact_id"]
    )
    fill = next(tool for tool in operations.as_tools() if tool.name == "fill_template")
    final = fill.invoke(
        {
            "template_id": template_doc["id"],
            "base_artifact_id": first["artifact_id"],
            "batches": [batch(47, 91), batch(92, 136)],
        }
    )
    assert final["validation"]["append_start"] == {"Entries": 137}
    assert final["validation"]["total_written_cells"] == 135 * 5
    assert [artifact["id"] for artifact in store.artifacts(workspace, task["id"])] == [
        first["artifact_id"]
    ]
    assert any(
        event["kind"] == "tool_start"
        and event["payload"].get("summary") == "计划：工作表「Entries」 第 2–46 行"
        for event in store.events(workspace, task["id"])
    )
    assert first_path.read_bytes() == first_bytes
    assert (
        Path(store.document(workspace, template_doc["id"])["path"]).read_bytes() == original_bytes
    )

    artifact = store.artifact(workspace, final["artifact_id"])
    book = load_workbook(artifact["path"])
    try:
        sheet = book["Entries"]
        assert list(sheet.values) == [tuple(headers), *expected]
        assert sheet["E136"].data_type == "s"
        assert sheet["A136"].number_format == "@"
        assert book["Protected"]["A2"].value == "=SUM(2,3)"
        assert "A1:B1" in book["Protected"].merged_cells
    finally:
        book.close()
    page = read.invoke(
        {
            "document_id": final["artifact_id"],
            "kind": "artifact",
            "include_structure": True,
            "limit": 2,
        }
    )
    final_sheet = page["structure"]["sheets"][0]
    assert final_sheet["header_row"] == final_sheet["row_index_base"] == 1
    assert final_sheet["append_start"] == final_sheet["next_row"] == 137
    assert page["report"]["base_artifact_id"] == first["artifact_id"]
    assert page["report_totals"]["patches"] == 675
    assert len(page["blocks"]) == len(page["report"]["patches"]) == 2
    evidence = page["report"]["patches"][0]["sources"][0]
    assert evidence["document_id"] == data["id"]
    assert evidence["address"] == "Records!A2:P2"
    assert evidence["quote"] == "A: 00001"


def test_append_rejects_gaps_wrong_template_and_structure_changes(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    book = Workbook()
    book.active.append(["Code", "Count"])
    raw = _save_book(book)
    first = store.add_document(workspace, "first.xlsx", "template", raw)
    second = store.add_document(workspace, "second.xlsx", "template", raw)
    task = store.create_task(workspace, "A1 10", first["id"])
    tool = next(
        tool
        for tool in DocumentTools(store, workspace, task["id"]).as_tools()
        if tool.name == "fill_template"
    )
    evidence = {"document_id": "task_input", "address": "request", "quote": "A1 10"}
    batch = {
        "sheet": "Sheet",
        "start_row": 2,
        "headers": ["Code", "Count"],
        "column_types": {"Count": "number"},
        "rows": [{"values": ["A1", 10], "sources": [evidence]}],
    }
    partial = tool.invoke({"template_id": first["id"], "batches": [batch]})
    base = {"template_id": first["id"], "base_artifact_id": partial["artifact_id"]}
    assert "连续" in tool.invoke({**base, "batches": [{**batch, "start_row": 4}]})["error"]
    assert "禁止覆盖" in tool.invoke({**base, "batches": [batch]})["error"]
    assert (
        "同一待填表格"
        in tool.invoke({**base, "template_id": second["id"], "batches": [batch]})["error"]
    )
    assert (
        "列名不存在"
        in tool.invoke(
            {
                **base,
                "batches": [{**batch, "headers": ["New", "Count"], "start_row": 3}],
            }
        )["error"]
    )
    assert (
        "引用原文不匹配"
        in tool.invoke(
            {
                **base,
                "batches": [
                    {
                        **batch,
                        "start_row": 3,
                        "rows": [
                            {
                                "values": ["A1", 10],
                                "sources": [{**evidence, "quote": "not in request"}],
                            }
                        ],
                    }
                ],
            }
        )["error"]
    )
    assert len(store.artifacts(workspace, task["id"])) == 1


def test_same_task_batch_chain_keeps_only_the_latest_download(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    base_url = f"/api/workspaces/{workspace}"
    form = Workbook()
    form.active.append(["Code"])
    raw = _save_book(form)
    template = store.add_document(workspace, "form.xlsx", "template", raw)
    conversation = store.create_conversation(workspace, "Work")["id"]
    with TestClient(app) as client:
        task_id = store.create_task(workspace, "Codes A B C D", template["id"], conversation)["id"]
        ops = DocumentTools(store, workspace, task_id)
        fill = next(tool for tool in ops.as_tools() if tool.name == "fill_template")
        ids, before_replacement = [], []
        for index, code in enumerate("ABCD", 2):
            result = fill.invoke(
                {
                    "template_id": template["id"],
                    "base_artifact_id": ids[-1] if ids else None,
                    "batches": [
                        {
                            "sheet": "Sheet",
                            "start_row": index,
                            "headers": ["Code"],
                            "rows": [
                                {
                                    "values": [code],
                                    "sources": [
                                        {
                                            "document_id": "task_input",
                                            "address": "request",
                                            "quote": "Codes A B C D",
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            )
            ids.append(result["artifact_id"])
            before_replacement.extend(store.artifacts(workspace, task_id))
            assert [artifact["id"] for artifact in store.artifacts(workspace, task_id)] == [ids[-1]]
        assert (
            "已有更新"
            in fill.invoke(
                {
                    "template_id": template["id"],
                    "base_artifact_id": ids[0],
                    "patches": [
                        {
                            "address": "Sheet!A3",
                            "value": "B",
                            "sources": [
                                {
                                    "document_id": "task_input",
                                    "address": "request",
                                    "quote": "Codes A B C D",
                                }
                            ],
                        }
                    ],
                }
            )["error"]
        )
        assert [artifact["id"] for artifact in store.recent_artifacts(workspace, conversation)] == [
            ids[-1]
        ]
        # A task completed before visibility filtering may still contain the old snapshot.
        store.finish_task(workspace, task_id, "completed", result={"artifacts": before_replacement})
        detail = client.get(f"{base_url}/tasks/{task_id}").json()
        assert [item["id"] for item in detail["artifacts"]] == [ids[-1]]
        assert [item["id"] for item in detail["result"]["artifacts"]] == [ids[-1]]
        for obsolete in ids[:-1]:
            assert client.get(f"{base_url}/artifacts/{obsolete}/download").status_code == 404
            assert not (store.root / workspace / "outputs" / f"{obsolete}.xlsx").exists()
        workbook = load_workbook(
            io.BytesIO(client.get(detail["artifacts"][0]["download_url"]).content)
        )
        try:
            assert list(workbook.active.values) == [("Code",), ("A",), ("B",), ("C",), ("D",)]
        finally:
            workbook.close()



def test_append_rows_supports_merged_title_banner_above_headers(tmp_path):
    from folio.documents.xlsx_write import write_xlsx

    template = tmp_path / "merged_banner.xlsx"
    output = tmp_path / "merged_banner_out.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "费用明细"
    ws.merge_cells("A1:C1")
    ws["A1"] = "2026年个人项目费用明细表"
    ws.append(["日期", "事项", "金额"])
    wb.save(template)
    wb.close()

    written, validation = write_xlsx(
        template,
        output,
        patches=[],
        batches=[
            {
                "sheet": "费用明细",
                "header_row": 2,
                "start_row": 3,
                "headers": ["日期", "事项", "金额"],
                "column_types": {"金额": "number"},
                "rows": [
                    {"values": ["2026-03-10", "测试服务器", 480], "sources": []},
                    {"values": ["2026-03-18", "差旅高铁票", 326.5], "sources": []},
                ],
            }
        ],
        original=template,
    )
    assert len(written) == 6
    assert validation["append_start"] == {"费用明细": 5}
    result = load_workbook(output)
    assert [str(r) for r in result["费用明细"].merged_cells.ranges] == ["A1:C1"]
    assert result["费用明细"]["B3"].value == "测试服务器"
    assert result["费用明细"]["C4"].value == 326.5
    result.close()
