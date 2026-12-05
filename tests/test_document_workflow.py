import io
import time
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import load_workbook
from workflow_support import ScriptedModel, call, template, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.tools import Citation, DocumentTools, Patch, SummaryRow


def test_deleted_document_is_hidden_from_library_and_search(tmp_path):
    from folio.store import Store

    app = create_app(
        Settings(data_dir=tmp_path), model=ScriptedModel(model="deepseek-flash", api_key="test")
    )
    store = Store(tmp_path)
    workspace = store.create_workspace("test")["id"]
    foreign = store.create_workspace("other")["id"]
    doc = store.add_document(workspace, "参考.txt", "source", "特殊检索词".encode())["id"]
    with TestClient(app) as client:
        url = f"/api/workspaces/{workspace}/documents/{doc}"
        assert client.delete(f"/api/workspaces/{foreign}/documents/{doc}").status_code == 404
        task = store.create_task(workspace, "处理资料", None)["id"]
        assert client.delete(url).status_code == 409
        store.finish_task(workspace, task, "completed")
        assert client.delete(url).status_code == 200
        assert client.get(f"/api/workspaces/{workspace}/documents").json() == []
        assert store.search_sources(workspace, ["特殊检索词"], 20) == []
        assert client.get(url + "/download").content.decode() == "特殊检索词"


def test_edit_and_extract_are_persisted(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("test")["id"]
    source = store.add_document(workspace, "resume.md", "source", "姓名：李明".encode())
    word = store.add_document(workspace, "form.docx", "source", template(".docx"))
    task = store.create_task(workspace, "修改", None)
    tools = DocumentTools(store, workspace, task["id"])
    citation = Citation(document_id=source["id"], address="line:0/offset:0", quote="姓名：李明")
    result = tools.extract([Patch(address="姓名", value="李明", sources=[citation])])
    assert Path(store.artifact(workspace, result["artifact_id"])["path"]).is_file()
    edited = tools.edit(word["id"], "员工", "人员", paragraph=0, bold=True, alignment="center")
    assert edited["name"] == "form · 已修改.docx"
    doc = Document(store.artifact(workspace, edited["artifact_id"])["path"])
    assert doc.paragraphs[0].text == "人员登记表"
    assert doc.paragraphs[0].runs[0].bold is True
    assert doc.paragraphs[0].alignment == 1
    assert (
        Document(store.document(workspace, word["id"])["path"]).paragraphs[0].text == "员工登记表"
    )


def test_seed_and_no_model_classification_reports_structure(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key=""))) as client:
        workspace = client.post("/api/workspaces", json={"name": "校园验收"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        seeded = client.post(base + "/seed")
        assert seeded.status_code == 201
        payload = seeded.json()
        assert payload == {
            "added_sources": 4,
            "added_templates": 2,
            "added_memories": 2,
            "default_template_id": payload["default_template_id"],
        }
        # Idempotent re-seed
        again = client.post(base + "/seed").json()
        assert again["added_sources"] == 0 and again["added_templates"] == 0

        docs = client.get(base + "/documents").json()
        # 4 sources + 2 templates + 2 memory backing docs
        assert len(docs) == 8
        assert all(d["doc_type"] for d in docs)

        job = client.post(base + "/classify", json={})
        assert job.status_code == 202
        job_id = job.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = client.get(f"{base}/classify/{job_id}").json()
            if state["status"] in {"completed", "failed"}:
                break
            time.sleep(0.02)
        assert state["status"] == "completed"
        assert len(state["items"]) == 6
        assert {item["recognition_source"] for item in state["items"]} == {"结构识别"}
        metadata = {item["name"]: item for item in state["items"]}
        assert metadata["大创项目立项与阶段进展报告.docx"]["doc_type"] == "Word 文档"
        grades = metadata["软件工程课程成绩与实践学时表.xlsx"]
        assert grades["doc_type"] == "Excel 工作簿"
        assert grades["data_types"] == ["表格结构"]


def test_async_classification_persists_validated_model_labels(tmp_path):
    model = ScriptedModel(model="deepseek-chat", api_key="test")
    model.responses = [
        AIMessage(
            content=(
                '{"doc_type":"Packing List","data_types":["Tracking"],'
                '"summary":"Shipment entries"}'
            ),
        )
    ]
    with TestClient(create_app(Settings(data_dir=tmp_path), model=model)) as client:
        workspace = client.post("/api/workspaces", json={"name": "Work"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        doc = client.post(
            base + "/documents", files={"file": ("manifest.txt", b"Box A, tracking 101")}
        ).json()
        ticket = client.post(base + "/classify", json={"document_ids": [doc["id"]]}).json()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = client.get(f"{base}/classify/{ticket['id']}").json()
            if state["status"] in ("completed", "failed"):
                break
            time.sleep(0.02)
        assert state["status"] == "completed"
        assert state["items"][0]["doc_type"] == "Packing List"
        assert state["items"][0]["recognition_source"] == "语义识别"
        assert state["items"][0]["data_types"] == ["基础文本", "Tracking"]
        assert client.get(base + "/documents").json()[0]["doc_type"] == "Packing List"


def test_invalid_classification_reports_structural_fallback(tmp_path):
    model = ScriptedModel(model="deepseek-chat", api_key="test")
    model.responses = [AIMessage(content="invalid model output")]
    with TestClient(create_app(Settings(data_dir=tmp_path), model=model)) as client:
        workspace = client.post("/api/workspaces", json={"name": "Work"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        doc = client.post(
            base + "/documents", files={"file": ("manifest.txt", b"Box A, tracking 101")}
        ).json()
        ticket = client.post(base + "/classify").json()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = client.get(f"{base}/classify/{ticket['id']}").json()
            if state["status"] in ("completed", "failed"):
                break
            time.sleep(0.02)
        assert state["status"] == "completed"
        assert state["items"][0]["recognition_source"] == "结构识别"
        assert state["items"][0]["doc_type"] == doc["doc_type"]
    log = (tmp_path / "logs" / "folio.log").read_text(encoding="utf-8")
    assert "WARNING folio.services.classification" in log
    assert "分类回退为结构识别（ValidationError）" in log
    assert "invalid model output" not in log


def test_generate_summary_table_xlsx_and_docx(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("summary")["id"]
    src = store.add_document(
        workspace,
        "awards.md",
        "source",
        "蓝桥杯江苏赛区一等奖 LQ2026JS0819\n计算机设计大赛省二等奖 JSJDS20260412".encode(),
    )
    task = store.create_task(workspace, "生成汇总表", None)
    tools = DocumentTools(store, workspace, task["id"])
    rows = [
        SummaryRow(
            values=["蓝桥杯", "江苏赛区一等奖", "LQ2026JS0819"],
            sources=[
                Citation(
                    document_id=src["id"],
                    address="line:0/offset:0",
                    quote="蓝桥杯江苏赛区一等奖 LQ2026JS0819",
                )
            ],
        ),
        SummaryRow(
            values=["计算机设计大赛", "省二等奖", "JSJDS20260412"],
            sources=[
                Citation(
                    document_id=src["id"],
                    address="line:1/offset:0",
                    quote="计算机设计大赛省二等奖 JSJDS20260412",
                )
            ],
        ),
    ]
    xl_res = tools.create_table(
        "学科竞赛获奖汇总表", ["赛事名称", "获奖等级", "证书编号"], rows, format="xlsx"
    )
    wb = load_workbook(store.artifact(workspace, xl_res["artifact_id"])["path"])
    assert wb.active["A1"].value == "学科竞赛获奖汇总表"
    assert wb.active["C3"].value == "LQ2026JS0819"
    wb.close()

    doc_res = tools.create_table(
        "学科竞赛获奖汇总表", ["赛事名称", "获奖等级", "证书编号"], rows, format="docx"
    )
    doc = Document(store.artifact(workspace, doc_res["artifact_id"])["path"])
    assert doc.tables[0].cell(2, 2).text == "JSJDS20260412"


def test_word_fill_preserves_unrelated_runs_and_paragraphs(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    document = Document()
    cell = document.add_table(rows=1, cols=1).cell(0, 0)
    paragraph = cell.paragraphs[0]
    paragraph.add_run("Code: ").bold = True
    paragraph.add_run("{{co").italic = True
    paragraph.add_run("de}}")
    paragraph.add_run(" (fixed)").underline = True
    cell.add_paragraph("Second paragraph")
    content = io.BytesIO()
    document.save(content)
    uploaded = store.add_document(workspace, "form.docx", "template", content.getvalue())
    task = store.create_task(workspace, "Use AX24.", uploaded["id"])
    citation = Citation(document_id="task_input", address="request", quote="AX24")
    result = DocumentTools(store, workspace, task["id"]).fill(
        uploaded["id"],
        [Patch(address="table:0/row:0/cell:0", value="AX24", sources=[citation])],
    )
    written = Document(store.artifact(workspace, result["artifact_id"])["path"])
    paragraphs = written.tables[0].cell(0, 0).paragraphs
    assert [p.text for p in paragraphs] == ["Code: AX24 (fixed)", "Second paragraph"]
    runs = paragraphs[0].runs
    assert runs[0].text == "Code: " and runs[0].bold
    assert runs[1].text == "AX24" and runs[1].italic
    assert runs[-1].text == " (fixed)" and runs[-1].underline


def test_rich_document_typography_and_replacements(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    workspace = store.create_workspace("format")["id"]
    buf = io.BytesIO()
    raw_doc = Document()
    raw_doc.add_paragraph("大创阶段总结")
    raw_doc.add_paragraph("目前文档助手原型已完成核心测试。")
    raw_doc.save(buf)
    uploaded = store.add_document(workspace, "进展报告.docx", "source", buf.getvalue())
    task = store.create_task(workspace, "排版文档", None)
    tools = DocumentTools(store, workspace, task["id"])

    first = tools.edit(
        uploaded["id"],
        old="文档助手原型",
        new="Folio 工作台",
        scope="title",
        font_name="黑体",
        font_size=16,
        bold=True,
        alignment="center",
        append_paragraphs=["四、下一步计划：完成课设结题答辩。"],
    )
    out1 = Document(store.artifact(workspace, first["artifact_id"])["path"])
    assert out1.paragraphs[1].text == "目前Folio 工作台已完成核心测试。"
    assert out1.paragraphs[2].text.startswith("四、下一步计划")
    rfonts = out1.paragraphs[0].runs[0]._element.rPr.find(qn("w:rFonts"))
    assert rfonts.get(qn("w:eastAsia")) == "黑体"

    # Also verify body indent & line spacing
    second = tools.edit(
        uploaded["id"],
        scope="body",
        font_name="宋体",
        font_size=12,
        line_spacing=1.5,
        first_line_indent_chars=2,
    )
    out2 = Document(store.artifact(workspace, second["artifact_id"])["path"])
    assert out2.paragraphs[1].paragraph_format.line_spacing == 1.5
    assert out2.paragraphs[1].paragraph_format.first_line_indent.pt == 24.0


def test_structured_extractions_database_and_excel_export(tmp_path):
    model = ScriptedModel(
        model="deepseek-chat", api_key="test", profile={"max_input_tokens": 64000}
    )
    app = create_app(Settings(data_dir=tmp_path), model=model)
    with TestClient(app) as client:
        workspace = client.post("/api/workspaces", json={"name": "提取测试"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        src = client.post(
            base + "/documents",
            files={
                "file": (
                    "info.txt",
                    "项目编号：202611451023\n批准经费：12000 元\n联系电话：13851902301".encode(),
                )
            },
        ).json()
        model.responses = [
            call(
                "save_extraction",
                {
                    "title": "大创核心指标",
                    "fields": [
                        {
                            "address": "项目编号",
                            "data_type": "identifier",
                            "record_group": "省级大创",
                            "value": "202611451023",
                            "sources": [
                                {
                                    "document_id": src["id"],
                                    "address": "line:0/offset:0",
                                    "quote": "202611451023",
                                }
                            ],
                        },
                        {
                            "address": "批准经费",
                            "data_type": "number",
                            "record_group": "省级大创",
                            "value": 12000,
                            "sources": [
                                {
                                    "document_id": src["id"],
                                    "address": "line:1/offset:0",
                                    "quote": "12000 元",
                                }
                            ],
                        },
                        {
                            "address": "联系电话",
                            "data_type": "contact",
                            "record_group": "负责人",
                            "value": "13851902301",
                            "sources": [
                                {
                                    "document_id": src["id"],
                                    "address": "line:2/offset:0",
                                    "quote": "13851902301",
                                }
                            ],
                        },
                    ],
                },
                1,
            ),
            AIMessage(content="已提取 3 项指标并保存入库。"),
        ]
        conv = client.post(base + "/conversations", json={"name": "新对话"}).json()["id"]
        task = client.post(
            base + "/tasks",
            json={"instruction": "提取项目关键信息入库", "conversation_id": conv},
        ).json()
        done = wait_task(client, base, task["id"])
        assert done["status"] == "completed"

        # Verify JSON artifact preview blocks are non-empty
        artifact_id = done["artifacts"][0]["id"]
        preview = client.get(f"{base}/artifacts/{artifact_id}").json()
        assert preview["total"] == 3
        assert preview["blocks"][0]["text"] == "202611451023"

        # Verify SQLite extractions table & explicit data types
        records = client.get(base + "/extractions").json()
        assert len(records) == 3
        by_name = {r["field_name"]: r["data_type"] for r in records}
        assert by_name == {
            "项目编号": "identifier",
            "批准经费": "number",
            "联系电话": "contact",
        }

        # Verify Excel export
        exported = client.get(base + "/extractions/export")
        assert exported.status_code == 200
        wb = load_workbook(io.BytesIO(exported.content))
        assert wb.active.max_row == 5  # title + header + 3 rows
        values = {label.value: value for _, label, value, *_ in wb.active.iter_rows(min_row=3)}
        assert values["批准经费"].data_type == "n" and values["批准经费"].value == 12000
        assert values["项目编号"].data_type == values["联系电话"].data_type == "s"
        wb.close()

        # Verify deletion endpoints
        assert client.delete(f"{base}/extractions/{records[0]['id']}").status_code == 200
        assert len(client.get(base + "/extractions").json()) == 2
        assert client.delete(f"{base}/conversations/{conv}").status_code == 200
        assert client.get(base + "/conversations").json() == []
