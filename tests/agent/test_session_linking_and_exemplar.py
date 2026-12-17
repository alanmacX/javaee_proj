import io
import json
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import Workbook, load_workbook
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.documents.docx_write import write_docx
from folio.documents.xlsx_write import write_xlsx
from folio.errors import NotFoundError
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch


def test_cross_session_linking_requires_user_permission_and_isolates_workspaces(tmp_path):
    store = Store(tmp_path)
    ws_a = store.create_workspace("A")["id"]
    ws_b = store.create_workspace("B")["id"]
    conv_b = store.create_conversation(ws_b, "Private B")["id"]
    with pytest.raises(NotFoundError):
        store.session_bundle(ws_a, conv_b)

    model = ScriptedModel(
        model="local",
        api_key="dummy",
        responses=[
            AIMessage(content="旧项目编号是 202611451023。"),
            call("recall_session", {"conversation_id": ""}, 1),
            AIMessage(content="已复用上一会话：202611451023"),
            call("recall_session", {"conversation_id": ""}, 2),
            AIMessage(content="未获得跨会话授权"),
        ],
    )
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        s = app.state.store
        ws = s.create_workspace("Work")["id"]
        base = f"/api/workspaces/{ws}"
        c1 = s.create_conversation(ws, "项目立项会话")["id"]
        t1 = client.post(
            base + "/tasks",
            json={"instruction": "记录项目编号 202611451023", "conversation_id": c1},
        ).json()["id"]
        assert wait_task(client, base, t1)["status"] == "completed"

        # Patch scripted call args to target c1 dynamically.
        model.responses[1].tool_calls[0]["args"]["conversation_id"] = c1
        model.responses[3].tool_calls[0]["args"]["conversation_id"] = c1

        def wait_session_prompt(tid: str):
            import time

            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = client.get(f"{base}/tasks/{tid}").json()
                if state.get("session_confirmation"):
                    return state
                time.sleep(0.02)
            raise AssertionError("未触发跨会话授权中断")

        c2 = s.create_conversation(ws, "后续填表会话")["id"]
        t2 = client.post(
            base + "/tasks",
            json={"instruction": "用上一会话编号", "conversation_id": c2},
        ).json()["id"]
        paused = wait_session_prompt(t2)
        assert paused["status"] == "running"
        assert paused["session_confirmation"]["sessions"][0]["id"] == c1

        resumed = client.post(
            f"{base}/tasks/{t2}/session-confirmation",
            json={"id": paused["session_confirmation"]["id"], "approved": True},
        )
        assert resumed.status_code == 202
        done = wait_task(client, base, t2)
        assert done["status"] == "completed"
        assert "202611451023" in str(model.tool_results[2])

        # Verify rejection in a third conversation blocks recall_session.
        c3 = s.create_conversation(ws, "拒绝授权会话")["id"]
        t3 = client.post(
            base + "/tasks",
            json={"instruction": "再次读取 c1", "conversation_id": c3},
        ).json()["id"]
        paused3 = wait_session_prompt(t3)
        client.post(
            f"{base}/tasks/{t3}/session-confirmation",
            json={"id": paused3["session_confirmation"]["id"], "approved": False},
        )
        done3 = wait_task(client, base, t3)
        assert done3["status"] == "completed"
        assert "未允许复用" in str(model.tool_results[4])


def test_clone_by_example_docx_and_xlsx_preserve_styles_headers_and_formulas(tmp_path):
    # Word exemplar (already filled, no placeholders)
    docx_src = tmp_path / "exemplar.docx"
    docx_out = tmp_path / "cloned.docx"
    doc = Document()
    p = doc.add_paragraph()
    r = p.add_run("申报学院：老学院")
    r.bold = True
    r.font.size = Pt(14)
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "姓名"
    tbl.cell(0, 1).text = "学号"
    tbl.cell(1, 0).text = "张三"
    tbl.cell(1, 1).text = "20200001"
    doc.save(docx_src)

    written, _ = write_docx(
        docx_src,
        docx_out,
        [
            {"address": "paragraph:0", "value": "申报学院：软件工程学院"},
            {"address": "table:0/row:1/cell:0", "value": "高焱"},
            {"address": "table:0/row:1/cell:1", "value": "2306010123"},
        ],
        (),
        original=docx_src,
        exemplar_mode=True,
    )
    assert len(written) == 3
    cloned_doc = Document(docx_out)
    assert cloned_doc.paragraphs[0].text == "申报学院：软件工程学院"
    assert cloned_doc.paragraphs[0].runs[0].bold is True
    assert cloned_doc.paragraphs[0].runs[0].font.size == Pt(14)
    assert cloned_doc.tables[0].cell(1, 0).text == "高焱"
    assert cloned_doc.tables[0].cell(1, 1).text == "2306010123"

    # Excel exemplar (already filled, no placeholders, has formula & header)
    xlsx_src = tmp_path / "exemplar.xlsx"
    xlsx_out = tmp_path / "cloned.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "成绩"
    sheet.append(["姓名", "分数"])
    sheet.append(["张三", 80])
    sheet.append(["平均", "=AVERAGE(B2:B2)"])
    sheet["B2"].number_format = "0.0"
    book.save(xlsx_src)
    book.close()

    with pytest.raises(ValueError, match="公式|表头"):
        write_xlsx(
            xlsx_src,
            xlsx_out,
            [{"address": "成绩!B3", "value": 99}],
            (),
            original=xlsx_src,
            exemplar_mode=True,
        )

    store = Store(tmp_path / "store")
    ws = store.create_workspace("Clone")["id"]
    tpl = store.add_document(ws, "成绩范例.xlsx", "template", xlsx_src.read_bytes())
    task_id = store.create_task(ws, "姓名高焱，分数94", tpl["id"])["id"]
    tools = DocumentTools(store, ws, task_id)
    res = tools.fill(
        tpl["id"],
        [
            Patch(
                address="成绩!A2",
                value="高焱",
                sources=[Citation(document_id="task_input", address="request", quote="高焱")],
            ),
            Patch(
                address="成绩!B2",
                value=94,
                sources=[Citation(document_id="task_input", address="request", quote="94")],
            ),
        ],
        exemplar_mode=True,
    )
    artifact = store.artifact(ws, res["artifact_id"])
    assert json.loads(artifact["report"])["exemplar_mode"] is True
    out_book = load_workbook(Path(artifact["path"]))
    assert out_book["成绩"]["A2"].value == "高焱"
    assert out_book["成绩"]["B2"].value == 94
    assert out_book["成绩"]["B2"].number_format == "0.0"
    assert out_book["成绩"]["B3"].value == "=AVERAGE(B2:B2)"
    out_book.close()
    assert io.BytesIO is not None
