import io

import pytest
from docx import Document
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import Workbook, load_workbook
from workflow_support import ScriptedModel, call, template, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.documents import parse
from folio.tools import Citation, DocumentTools, Patch


@pytest.mark.parametrize(
    "suffix,address",
    [
        (".xlsx", "登记表!B1"),
        (".docx", "table:0/row:0/cell:1"),
    ],
)
def test_harness_upload_fill_download(tmp_path, suffix, address):
    model = ScriptedModel(
        model="deepseek-chat", api_key="test", profile={"max_input_tokens": 64000}
    )
    app = create_app(Settings(data_dir=tmp_path), model=model)
    with TestClient(app) as client:
        workspace = client.post("/api/workspaces", json={"name": "个人资料"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        source = client.post(
            base + "/documents", files={"file": ("简历.md", "姓名：李明\n专业：软件工程".encode())}
        ).json()
        uploaded = client.post(
            base + "/documents",
            data={"role": "template"},
            files={"file": ("登记表" + suffix, template(suffix))},
        ).json()
        patch = {
            "address": address,
            "value": "李明",
            "sources": [
                {
                    "document_id": source["id"],
                    "address": "line:0/offset:0",
                    "quote": "姓名：李明",
                }
            ],
        }
        model.responses = [
            call("list_documents", {}, 1),
            call("read_document", {"document_id": uploaded["id"]}, 2),
            call("search_sources", {"queries": ["姓名"]}, 3),
            call(
                "fill_template",
                {"template_id": uploaded["id"], "patches": [patch], "missing": []},
                4,
            ),
            AIMessage(content="登记表已填写。"),
        ]
        response = client.post(
            base + "/tasks",
            json={"instruction": "用我的资料填写表格", "template_id": uploaded["id"]},
        )
        assert response.status_code == 202
        task_id = response.json()["id"]
        task = wait_task(client, base, task_id)
        assert task["status"] == "completed", task
        assert task["duration_ms"] is not None
        assert len(task["artifacts"]) == 1
        artifact = task["artifacts"][0]
        assert artifact["report"]["patches"][0]["sources"][0]["quote"] == "姓名：李明"
        downloaded = client.get(artifact["download_url"])
        result = tmp_path / ("result" + suffix)
        result.write_bytes(downloaded.content)
        assert {b["address"]: b["text"] for b in parse(result)}[address] == "李明"
        if suffix == ".xlsx":
            book = load_workbook(result)
            assert book.active["B2"].value == "=1+1"
            assert "B1:C1" in book.active.merged_cells
            assert book.active["B1"].number_format == "@"
            book.close()
        else:
            assert Document(result).tables[0].cell(0, 1).paragraphs[0].runs[0].bold
        assert model.offered_tools == {
            "list_documents",
            "read_document",
            "search_sources",
            "fill_template",
            "generate_table",
            "save_extraction",
            "edit_document",
            "remember_user_fact",
            "task",
        }
        events = client.get(base + f"/tasks/{task_id}/events").json()
        assert any(e["kind"] == "tool_end" for e in events)
        assert events[-1]["payload"]["status"] == "completed"
        other = client.post("/api/workspaces", json={"name": "另一个人"}).json()["id"]
        assert client.get(artifact["download_url"].replace(workspace, other)).status_code == 404


def test_reject_unverified_citations_and_template_overwrites(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("test")["id"]
    source = store.add_document(workspace, "resume.txt", "source", "姓名：李明".encode())
    form = store.add_document(workspace, "template.xlsx", "template", template(".xlsx"))
    task = store.create_task(workspace, "填写", form["id"])
    tools = DocumentTools(store, workspace, task["id"])
    citation = Citation(document_id=source["id"], address="line:0/offset:0", quote="不存在")
    patch = Patch(address="登记表!B1", value="李明", sources=[citation])
    with pytest.raises(ValueError, match="引用原文不匹配"):
        tools.fill(form["id"], [patch], [])
    citation.quote = "姓名：李明"
    patch.address = "登记表!A1"
    with pytest.raises(ValueError, match="禁止覆盖"):
        tools.fill(form["id"], [patch], [])
    patch.address = "登记表!B2"
    with pytest.raises(ValueError, match="禁止覆盖"):
        tools.fill(form["id"], [patch], [])
    patch.address = "登记表!C1"
    with pytest.raises(ValueError, match="合并从属单元格"):
        tools.fill(form["id"], [patch], [])
    assert store.artifacts(workspace, task["id"]) == []
    patch.address = "登记表!B1"
    patch.value = '=HYPERLINK("https://example.com")'
    artifact = tools.fill(form["id"], [patch], [])
    book = load_workbook(store.artifact(workspace, artifact["artifact_id"])["path"])
    assert book.active["B1"].data_type == "s"
    book.close()


@pytest.mark.parametrize("select_template", [False, True])
def test_one_request_fills_multiple_formats(tmp_path, select_template):
    model = ScriptedModel(model="deepseek-flash", api_key="test")
    with TestClient(create_app(Settings(data_dir=tmp_path), model=model)) as client:
        workspace = client.post("/api/workspaces", json={"name": "test"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        files = [
            ("登记.xlsx", template(".xlsx"), "登记表!B1"),
            ("回执.docx", template(".docx"), "table:0/row:0/cell:1"),
            ("回执.txt", "姓名：\r\n固定说明保留\r\n".encode("gb18030"), "line:0/offset:0"),
        ]
        calls = []
        for index, (name, content, address) in enumerate(files):
            response = client.post(
                base + "/documents",
                data={"role": "template" if index == 0 else "source"},
                files={"file": (name, content)},
            )
            assert response.status_code == 201, response.text
            document = response.json()["id"]
            calls.append(
                {
                    "name": "fill_template",
                    "id": str(index),
                    "args": {
                        "template_id": document,
                        "missing": [],
                        "patches": [
                            {
                                "address": address,
                                "value": "程曦",
                                "sources": [
                                    {
                                        "document_id": "task_input",
                                        "address": "request",
                                        "quote": "程曦",
                                    }
                                ],
                            }
                        ],
                    },
                }
            )
        model.responses = [AIMessage(content="", tool_calls=calls), AIMessage(content="填完了。")]
        request = {"instruction": "把登记表和两份回执都填一下，姓名写程曦。"}
        if select_template:
            request["template_id"] = calls[0]["args"]["template_id"]
        response = client.post(base + "/tasks", json=request)
        assert response.status_code == 202, response.text
        task = wait_task(client, base, response.json()["id"])
        assert task["status"] == "completed"
        assert len(task["artifacts"]) == 3
        for artifact in task["artifacts"]:
            assert artifact["report"]["patches"][0]["sources"][0]["document_id"] == "task_input"
            data = client.get(artifact["download_url"]).content
            if artifact["name"].endswith(".txt"):
                assert data.decode("gb18030") == "姓名：程曦\r\n固定说明保留\r\n"
            elif artifact["name"].endswith(".docx"):
                assert Document(io.BytesIO(data)).tables[0].cell(0, 1).text == "程曦"
            else:
                book = load_workbook(io.BytesIO(data))
                assert book.active["B1"].value == "程曦"
                book.close()


def test_numeric_value_round_trip(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("test")["id"]
    source = store.add_document(workspace, "hours.txt", "source", b"hours: 16")
    form = store.add_document(workspace, "template.xlsx", "template", template(".xlsx"))
    task = store.create_task(workspace, "填写学时", form["id"])
    tools = DocumentTools(store, workspace, task["id"])
    citation = Citation(document_id=source["id"], address="line:0/offset:0", quote="hours: 16")
    result = tools.fill(
        form["id"], [Patch(address="登记表!B1", value=16.0, sources=[citation])], []
    )
    book = load_workbook(store.artifact(workspace, result["artifact_id"])["path"])
    assert book.active["B1"].value == 16
    assert book.active["B1"].data_type == "n"
    book.close()


def test_multirow_excel_and_inline_word_placeholder_filling(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("roster")["id"]
    src = store.add_document(
        workspace,
        "members.txt",
        "source",
        "学院：金陵科技学院软件工程学院\n高焱 2306010123\n蒋徐杰 2306010124".encode(),
    )

    # Header-only Excel template (max_row == 1), dynamically filled into rows 2 & 3
    xl_buf = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "成员名单"
    ws.append(["姓名", "学号"])
    wb.save(xl_buf)
    xl_tpl = store.add_document(workspace, "名单模板.xlsx", "template", xl_buf.getvalue())

    task1 = store.create_task(workspace, "填写名单", xl_tpl["id"])
    tools1 = DocumentTools(store, workspace, task1["id"])
    c1 = Citation(document_id=src["id"], address="line:1/offset:0", quote="高焱 2306010123")
    c2 = Citation(document_id=src["id"], address="line:2/offset:0", quote="蒋徐杰 2306010124")
    filled_xl = tools1.fill(
        xl_tpl["id"],
        [
            Patch(address="成员名单!A2", value="高焱", sources=[c1]),
            Patch(address="成员名单!B2", value="2306010123", sources=[c1]),
            Patch(address="成员名单!A3", value="蒋徐杰", sources=[c2]),
            Patch(address="成员名单!B3", value="2306010124", sources=[c2]),
        ],
        [],
    )
    out_wb = load_workbook(store.artifact(workspace, filled_xl["artifact_id"])["path"])
    assert out_wb["成员名单"]["A2"].value == "高焱"
    assert out_wb["成员名单"]["B3"].value == "2306010124"
    out_wb.close()

    # Word template with inline placeholder + dynamically appended table row
    doc_buf = io.BytesIO()
    wdoc = Document()
    wdoc.add_paragraph("填报学院：{{填报学院}}")
    wtable = wdoc.add_table(rows=2, cols=2)
    wtable.cell(0, 0).text = "姓名"
    wtable.cell(0, 1).text = "学号"
    wdoc.save(doc_buf)
    doc_tpl = store.add_document(workspace, "申报表.docx", "template", doc_buf.getvalue())

    task2 = store.create_task(workspace, "填写Word表", doc_tpl["id"])
    tools2 = DocumentTools(store, workspace, task2["id"])
    c0 = Citation(
        document_id=src["id"], address="line:0/offset:0", quote="金陵科技学院软件工程学院"
    )
    filled_doc = tools2.fill(
        doc_tpl["id"],
        [
            Patch(address="paragraph:0", value="金陵科技学院软件工程学院", sources=[c0]),
            Patch(address="table:0/row:1/cell:0", value="高焱", sources=[c1]),
            Patch(address="table:0/row:1/cell:1", value="2306010123", sources=[c1]),
            Patch(address="table:0/row:2/cell:0", value="蒋徐杰", sources=[c2]),
            Patch(address="table:0/row:2/cell:1", value="2306010124", sources=[c2]),
        ],
        [],
    )
    out_doc = Document(store.artifact(workspace, filled_doc["artifact_id"])["path"])
    assert out_doc.paragraphs[0].text == "填报学院：金陵科技学院软件工程学院"
    assert len(out_doc.tables[0].rows) == 3
    assert out_doc.tables[0].cell(2, 0).text == "蒋徐杰"


def test_read_steps_name_resource_and_use_the_actual_page_range(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("Read")["id"]
    document = Document()
    for index in range(103):
        document.add_paragraph(f"Entry {index + 1}")
    buffer = io.BytesIO()
    document.save(buffer)
    source = store.add_document(workspace, "Reading notes.docx", "source", buffer.getvalue())
    task_id = store.create_task(workspace, "Read notes", None)["id"]
    ops = DocumentTools(store, workspace, task_id)
    read = next(tool for tool in ops.as_tools() if tool.name == "read_document")
    read.invoke({"document_id": source["id"], "limit": 100})
    read.invoke({"document_id": source["id"], "offset": 100, "limit": 100})
    edited = ops.edit(source["id"], "Entry 1", "Record 1")
    read.invoke({"document_id": edited["artifact_id"], "kind": "artifact", "limit": 1})
    events = store.events(workspace, task_id)
    assert [event["payload"]["summary"] for event in events if event["kind"] == "tool_end"] == [
        "Reading notes.docx · 第 1–100 段",
        "Reading notes.docx · 第 101–103 段",
        "Reading notes · 已修改.docx · 第 1 段",
    ]
    assert events[0]["payload"]["call_id"] == events[1]["payload"]["call_id"]
