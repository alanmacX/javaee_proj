import io
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage
from openpyxl import Workbook
from workflow_support import ScriptedModel, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.documents.validation import DocumentValidationError
from folio.store import Store
from folio.tools import DocumentTools
from folio.tools.models import Citation, Patch, RowBatch, TableRow
from folio.tools.reviewer import review_write_discrepancies


class _StubReviewModel:
    def __init__(self, reply_or_exc):
        self._reply = reply_or_exc
        self.calls = 0
        self.payloads = []

    def invoke(self, messages):
        self.calls += 1
        self.payloads.append(messages)
        if isinstance(self._reply, Exception):
            raise self._reply
        content = (
            self._reply
            if isinstance(self._reply, str)
            else json.dumps(self._reply, ensure_ascii=False)
        )
        return SimpleNamespace(text=content, content=content)


def _table_template() -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "获奖清单"
    sheet["A1"] = "序号"
    sheet["B1"] = "奖项名称"
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def _kv_template() -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "登记表"
    sheet["A1"] = "姓名"
    sheet["B1"] = ""
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def test_review_write_discrepancies_verdicts_and_fail_open():
    discrepancies = [
        {
            "path": ["batches", 0, "rows", 0, "values", 0],
            "address": "序号",
            "value": 1,
            "rule_issue": "数值不匹配",
        },
        {
            "path": ["patches", 0],
            "address": "证书号",
            "value": "ZS-01",
            "rule_issue": "原文未逐字匹配",
        },
        {"path": ["patches", 1], "address": "金额", "value": 9999, "rule_issue": "数值不匹配"},
    ]
    fenced = (
        "```json\n"
        + json.dumps(
            {
                "decisions": [
                    {"id": 0, "verdict": "approve", "note": ""},
                    {"id": 1, "verdict": "notice", "note": "证书号格式略有省略，请人工核对"},
                    {"id": 2, "verdict": "reject", "note": "原文金额为 100，非 9999"},
                ]
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    notices, rejections = review_write_discrepancies(_StubReviewModel(fenced), discrepancies)
    assert notices == ["证书号格式略有省略，请人工核对"]
    assert rejections == [(["patches", 1], "原文金额为 100，非 9999")]

    notices_err, rej_err = review_write_discrepancies(
        _StubReviewModel(RuntimeError("upstream down")), discrepancies[:1]
    )
    assert len(notices_err) == 1 and "待人工核对" in notices_err[0]
    assert rej_err == []

    notices_bad, rej_bad = review_write_discrepancies(
        _StubReviewModel("not json at all"), discrepancies[:1]
    )
    assert len(notices_bad) == 1 and "待人工核对" in notices_bad[0]
    assert rej_bad == []


def test_fill_with_llm_reviewer_allows_row_index_and_soft_notices(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("test")["id"]
    source = store.add_document(ws, "proof.md", "source", "获奖：第十届软件杯一等奖".encode())
    form = store.add_document(ws, "list.xlsx", "template", _table_template())
    task = store.create_task(ws, "填写获奖清单", form["id"])

    reviewer = _StubReviewModel(
        {
            "decisions": [
                {"id": 0, "verdict": "notice", "note": "年份后缀略有补充，请核对原文"},
                {"id": 1, "verdict": "approve", "note": "自增序号"},
            ]
        }
    )
    tools = DocumentTools(store, ws, task["id"], review_model=reviewer)
    result = tools.fill(
        form["id"],
        batches=[
            RowBatch(
                sheet="获奖清单",
                headers=["序号", "奖项名称"],
                start_row=2,
                rows=[
                    TableRow(
                        values=[1, "第十届软件杯一等奖"],
                        sources=[
                            Citation(
                                document_id=source["id"],
                                address="line:0/offset:0",
                                quote="获奖：第十届软件杯一等奖（2025）",
                            )
                        ],
                    )
                ],
            )
        ],
    )
    assert result["artifact_id"]
    assert "年份后缀略有补充，请核对原文" in result["report"]["notices"]
    assert reviewer.calls == 1
    events = [e for e in store.events(ws, task["id"]) if e["kind"] == "review"]
    assert len(events) == 1
    assert events[0]["payload"] == {"checked": 2, "notices": 1, "rejected": 0}


def test_fill_whitespace_quote_difference_skips_reviewer_llm(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("test")["id"]
    source = store.add_document(ws, "info.md", "source", "姓名：  张三   软件工程".encode())
    form = store.add_document(ws, "kv.xlsx", "template", _kv_template())
    task = store.create_task(ws, "填姓名", form["id"])

    reviewer = _StubReviewModel({"decisions": []})
    tools = DocumentTools(store, ws, task["id"], review_model=reviewer)
    result = tools.fill(
        form["id"],
        patches=[
            Patch(
                address="登记表!B1",
                value="张三",
                sources=[
                    Citation(
                        document_id=source["id"],
                        address="line:0/offset:0",
                        quote="姓名： 张三 软件工程",
                    )
                ],
            )
        ],
    )
    assert result["artifact_id"]
    assert reviewer.calls == 0


def test_fill_with_llm_reviewer_rejects_fabrication(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("test")["id"]
    source = store.add_document(ws, "info.md", "source", "经费：100元".encode())
    form = store.add_document(ws, "kv.xlsx", "template", _kv_template())
    task = store.create_task(ws, "填经费", form["id"])

    reviewer = _StubReviewModel(
        {"decisions": [{"id": 0, "verdict": "reject", "note": "该金额与原文 100 元不符"}]}
    )
    tools = DocumentTools(store, ws, task["id"], review_model=reviewer)
    with pytest.raises(DocumentValidationError) as exc_info:
        tools.fill(
            form["id"],
            patches=[
                Patch(
                    address="登记表!B1",
                    value=9999,
                    data_type="number",
                    sources=[
                        Citation(
                            document_id=source["id"],
                            address="line:0/offset:0",
                            quote="经费：100元",
                        )
                    ],
                )
            ],
        )
    assert exc_info.value.details["code"] == "llm_review_rejected"
    assert "该金额与原文 100 元不符" in str(exc_info.value)


def test_read_document_dedup_returns_cached_marker(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("test")["id"]
    source = store.add_document(ws, "notes.md", "source", "第一行\n第二行".encode())
    task = store.create_task(ws, "读取", None)
    tools = DocumentTools(store, ws, task["id"])

    first = tools.read(source["id"], offset=0, limit=60)
    assert len(first["blocks"]) == 2

    second = tools.read(source["id"], offset=0, limit=60)
    assert second["cached"] is True
    assert "勿重复读取" in second["notice"]

    different_structure = tools.read(source["id"], offset=0, limit=60, include_structure=True)
    assert "structure" in different_structure


def test_confirmed_memories_context_includes_direct_citation_fields(tmp_path):
    from fastapi.testclient import TestClient

    model = ScriptedModel(
        model="deepseek-chat",
        api_key="test",
        profile={"max_input_tokens": 64000},
        responses=[AIMessage(content="收到")],
    )
    app = create_app(Settings(data_dir=tmp_path), model=model)
    with TestClient(app) as client:
        ws = client.post("/api/workspaces", json={"name": "默认工作台"}).json()["id"]
        app.state.store.remember(ws, "学号", "2024001", category="个人身份")
        task = client.post(
            f"/api/workspaces/{ws}/tasks",
            json={"instruction": "查看常用信息"},
        ).json()["id"]
        assert wait_task(client, f"/api/workspaces/{ws}", task)["status"] == "completed"
        system_prompt = "\n".join(model.system_inputs[-1])
        assert '"address": "line:0/offset:0"' in system_prompt
        assert '"quote": "学号：2024001"' in system_prompt


def test_fill_docx_multiple_images_same_placeholder_and_document_edit_base(tmp_path):
    from docx import Document as DocxDocument
    from PIL import Image

    from folio.services.trace import model_reasoning_text
    from folio.tools.models import ImageEmbed

    msg = SimpleNamespace(additional_kwargs={"reasoning_content": "  检查 key=sk-secret  "})
    assert model_reasoning_text(msg, Settings(api_key="sk-secret")) == "检查 key=[密钥已隐藏]"

    doc = DocxDocument()
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "姓名"
    tbl.cell(0, 1).text = "{{姓名}}"
    tbl.cell(1, 0).text = "截图"
    tbl.cell(1, 1).text = "{{截图}}"
    buf = io.BytesIO()
    doc.save(buf)

    img_buf = io.BytesIO()
    Image.new("RGB", (20, 20), (10, 80, 160)).save(img_buf, format="PNG")

    store = Store(tmp_path)
    ws = store.create_workspace("test")["id"]
    source = store.add_document(ws, "info.md", "source", "姓名：王五".encode())
    img1 = store.add_document(ws, "p1.png", "source", img_buf.getvalue())
    img2 = store.add_document(ws, "p2.png", "source", img_buf.getvalue())
    form = store.add_document(ws, "form.docx", "template", buf.getvalue())
    task = store.create_task(ws, "填表", form["id"])
    tools = DocumentTools(store, ws, task["id"])

    edited = tools.edit(form["id"], append_paragraphs=["补充说明"])
    filled = tools.fill(
        form["id"],
        base_artifact_id=edited["artifact_id"],
        patches=[
            Patch(
                address="table:0/row:0/cell:1",
                value="王五",
                sources=[
                    Citation(
                        document_id=source["id"],
                        address="line:0/offset:0",
                        quote="姓名：王五",
                    )
                ],
            )
        ],
        images=[
            ImageEmbed(
                source_document_id=img1["id"],
                address="table:0/row:1/cell:1",
                replace_placeholder="{{截图}}",
            ),
            ImageEmbed(
                source_document_id=img2["id"],
                address="table:0/row:1/cell:1",
                replace_placeholder="{{截图}}",
            ),
        ],
    )
    assert filled["artifact_id"]
    assert filled["report"]["base_artifact_id"] == edited["artifact_id"]


def test_streaming_reasoning_deltas_coalesced_and_redacted(tmp_path):
    from fastapi.testclient import TestClient
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    class StreamingReasoningModel(ScriptedModel):
        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    additional_kwargs={"reasoning_content": "先检查文档并验证 secret="},
                )
            )
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    additional_kwargs={
                        "reasoning_content": (
                            "sk-test-key-12345，这段推理内容比较长足以触发流式分段输出。"
                        )
                    },
                )
            )
            yield ChatGenerationChunk(message=AIMessageChunk(content="处理完成。"))

    model = StreamingReasoningModel(
        model="deepseek-chat",
        api_key="sk-test-key-12345",
        profile={"max_input_tokens": 64000},
    )
    app = create_app(Settings(data_dir=tmp_path, api_key="sk-test-key-12345"), model=model)
    with TestClient(app) as client:
        ws = client.post("/api/workspaces", json={"name": "默认工作台"}).json()["id"]
        task = client.post(
            f"/api/workspaces/{ws}/tasks",
            json={"instruction": "检查一下"},
        ).json()["id"]
        assert wait_task(client, f"/api/workspaces/{ws}", task)["status"] == "completed"
        events = app.state.store.events(ws, task)
        deltas = [e["payload"] for e in events if e["kind"] == "reasoning_delta"]
        full_events = [e for e in events if e["kind"] == "reasoning"]
        joined = "".join(d["text"] for d in deltas)
        assert "先检查文档" in joined
        assert "sk-test-key-12345" not in joined
        assert "[密钥已隐藏]" in joined
        assert any(d.get("done") for d in deltas)
        assert full_events == []


def test_exemplar_preview_dict_rich_table_and_cell_image_width_clamp(tmp_path):
    from docx import Document as DocxDocument
    from docx.shared import Cm
    from PIL import Image

    from folio.documents.docx_advanced import generate_rich_docx
    from folio.documents.docx_media import embed_images_in_docx
    from folio.services.artifacts import read_artifact

    book = Workbook()
    ws_sheet = book.active
    ws_sheet.title = "明细"
    ws_sheet["A1"] = "项目"
    ws_sheet["B1"] = "金额"
    ws_sheet["A2"] = "去年比赛"
    ws_sheet["B2"] = 100
    xlsx_buf = io.BytesIO()
    book.save(xlsx_buf)

    store = Store(tmp_path)
    ws = store.create_workspace("test")["id"]
    src = store.add_document(ws, "src.md", "source", "项目：今年比赛，金额：200".encode())
    tpl = store.add_document(ws, "exemplar.xlsx", "template", xlsx_buf.getvalue())
    task = store.create_task(ws, "克隆", tpl["id"])
    tools = DocumentTools(store, ws, task["id"])
    filled = tools.fill(
        tpl["id"],
        exemplar_mode=True,
        patches=[
            Patch(
                address="明细!A2",
                value="今年比赛",
                sources=[
                    Citation(
                        document_id=src["id"],
                        address="line:0/offset:0",
                        quote="项目：今年比赛",
                    )
                ],
            ),
            Patch(
                address="明细!B2",
                value=200,
                data_type="number",
                sources=[
                    Citation(
                        document_id=src["id"],
                        address="line:0/offset:0",
                        quote="金额：200",
                    )
                ],
            ),
        ],
    )
    preview = read_artifact(store, ws, filled["artifact_id"], 0, 60)
    assert preview["grids"]

    rich_out = tmp_path / "rich.docx"
    generate_rich_docx(
        rich_out,
        title="报账说明",
        sections=[
            {
                "heading": "清单",
                "table": {
                    "columns": ["名称", "金额"],
                    "rows": [{"名称": "专利代理费", "金额": 3200}],
                },
            }
        ],
    )
    assert "专利代理费" in DocxDocument(rich_out).tables[0].cell(1, 0).text

    img_path = tmp_path / "pic.png"
    Image.new("RGB", (400, 200), (20, 60, 120)).save(img_path, format="PNG")
    narrow_doc = DocxDocument()
    tbl = narrow_doc.add_table(rows=1, cols=1)
    tbl.cell(0, 0).width = Cm(5.0)
    embed_images_in_docx(
        narrow_doc,
        [{"image_path": str(img_path), "address": "table:0/row:0/cell:0", "width_cm": 16.0}],
    )
    assert narrow_doc.inline_shapes[0].width <= Cm(4.65)


def test_edit_document_layout_primitives_adjust_images_table_layout_and_page_setup(tmp_path):
    from docx import Document as DocxDocument
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm
    from openpyxl import load_workbook
    from PIL import Image

    from folio.tools.models import ImageAdjust, PageSetupRule, TableLayoutRule

    img_path = tmp_path / "shot.png"
    Image.new("RGB", (600, 300), (40, 100, 180)).save(img_path, format="PNG")

    docx_obj = DocxDocument()
    tbl = docx_obj.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "项目"
    tbl.cell(0, 1).text = "证明"
    tbl.cell(1, 0).text = "截图"
    tbl.cell(1, 1).width = Cm(6.0)
    tbl.cell(1, 1).paragraphs[0].add_run().add_picture(str(img_path), width=Cm(10.0))
    docx_buf = io.BytesIO()
    docx_obj.save(docx_buf)

    book = Workbook()
    sheet = book.active
    sheet.title = "明细"
    sheet["A1"] = "序号"
    sheet["B1"] = "内容"
    sheet["A2"] = 1
    sheet["B2"] = "测试"
    xlsx_buf = io.BytesIO()
    book.save(xlsx_buf)

    store = Store(tmp_path)
    ws = store.create_workspace("layout")["id"]
    doc_rec = store.add_document(ws, "form.docx", "template", docx_buf.getvalue())
    xls_rec = store.add_document(ws, "sheet.xlsx", "template", xlsx_buf.getvalue())
    task = store.create_task(ws, "微调格式", doc_rec["id"])
    tools = DocumentTools(store, ws, task["id"])

    edited_docx = tools.edit(
        doc_rec["id"],
        adjust_images=[
            ImageAdjust(
                address="table:0/row:1/cell:1",
                image_index=0,
                width_cm=9.0,
                fit_cell=True,
                alignment="center",
            )
        ],
        table_layouts=[
            TableLayoutRule(table=0, column_widths_cm=[4.0, 6.0], prevent_row_split=True)
        ],
    )
    out_docx = DocxDocument(store.artifact(ws, edited_docx["artifact_id"])["path"])
    assert out_docx.inline_shapes[0].width <= Cm(5.65)
    assert out_docx.tables[0].cell(1, 1).paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert out_docx.tables[0].rows[1]._tr.trPr.find(qn("w:cantSplit")) is not None

    edited_xlsx = tools.edit(
        xls_rec["id"],
        page_setup=[PageSetupRule(orientation="landscape", fit_to_width=1, fit_to_height=0)],
    )
    out_book = load_workbook(store.artifact(ws, edited_xlsx["artifact_id"])["path"])
    out_ws = out_book["明细"]
    assert out_ws.page_setup.orientation == out_ws.ORIENTATION_LANDSCAPE
    assert out_ws.sheet_properties.pageSetUpPr.fitToPage is True
    assert out_ws.page_setup.fitToWidth == 1
    assert out_ws.page_setup.fitToHeight == 0


def test_create_task_accepts_source_docx_as_template(tmp_path):
    from docx import Document as DocxDocument

    store = Store(tmp_path)
    ws = store.create_workspace("source-template")["id"]
    buf = io.BytesIO()
    doc = DocxDocument()
    doc.add_paragraph("姓名：")
    doc.save(buf)
    src = store.add_document(ws, "form.docx", "source", buf.getvalue())
    task = store.create_task(ws, "填写表格", src["id"])
    assert task["template_id"] == src["id"]

    txt_src = store.add_document(ws, "note.txt", "source", b"hello")
    with pytest.raises(ValueError, match="所选文件不是有效的待填表格"):
        store.create_task(ws, "尝试填写TXT", txt_src["id"])


def test_batch_patches_auto_detects_header_below_merged_banner():
    from docx import Document as DocxDocument

    from folio.documents.docx_write import batch_patches

    doc = DocxDocument()
    table = doc.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "申请表总标题"
    table.cell(1, 0).text = "类别"
    table.cell(1, 1).text = "成果名称"
    table.cell(1, 2).text = "分值"
    patches = batch_patches(
        doc,
        [
            {
                "table": 0,
                "header_row": None,
                "headers": ["类别", "成果名称", "分值"],
                "start_row": 2,
                "column_types": {},
                "rows": [
                    {
                        "values": ["竞赛", "软件杯", 9.0],
                        "sources": [],
                        "cell_sources": {},
                        "derivations": {},
                    }
                ],
            }
        ],
    )
    assert [p["address"] for p in patches] == [
        "table:0/row:2/cell:0",
        "table:0/row:2/cell:1",
        "table:0/row:2/cell:2",
    ]


def test_typed_value_coerces_numeric_strings():
    from folio.documents.metadata import typed_value

    assert typed_value("9.0", "number", "paragraph:3") == 9.0
    assert typed_value("1,250", "number", "paragraph:3") == 1250
    with pytest.raises(ValueError, match="该位置须填写数值"):
        typed_value("abc", "number", "paragraph:3")
    with pytest.raises(ValueError, match="该位置须填写数值"):
        typed_value(True, "number", "paragraph:3")


def test_typed_value_normalizes_dates_and_numeric_text():
    from datetime import datetime

    from folio.documents.metadata import typed_value

    assert typed_value("2026/4/8", "date", "A1") == datetime(2026, 4, 8)
    assert typed_value("2026年4月8日", "date", "A1") == datetime(2026, 4, 8)
    assert typed_value("2026.04.08 14:30", "date", "A1") == datetime(2026, 4, 8, 14, 30)
    assert typed_value(202306010118, "identifier", "A2") == "202306010118"
    assert typed_value(12345, "text", "A3") == "12345"
    with pytest.raises(ValueError, match="该位置须填写文本"):
        typed_value(True, "text", "A4")


def test_xlsx_batch_patches_auto_header_and_whitespace_match():
    from folio.documents.xlsx_write import _batch_patches

    book = Workbook()
    sheet = book.active
    sheet.title = "报销明细"
    sheet["A1"] = "2026 年度报销明细表"
    sheet["A2"] = "项目"
    sheet["B2"] = "报销\n金额"
    patches, _, _ = _batch_patches(
        book,
        [
            {
                "sheet": "报销明细",
                "header_row": None,
                "headers": ["项目", "报销 金额"],
                "start_row": 3,
                "column_types": {},
                "rows": [
                    {
                        "values": ["蓝桥杯", 300],
                        "sources": [],
                        "cell_sources": {},
                        "derivations": {},
                    }
                ],
            }
        ],
        {},
    )
    assert [p["address"] for p in patches] == ["报销明细!A3", "报销明细!B3"]


def test_continuation_skips_idempotent_patch_but_blocks_overwrite(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("idem")["id"]
    book = Workbook()
    sheet = book.active
    sheet.title = "表1"
    sheet["A1"] = "姓名"
    sheet["B1"] = ""
    sheet["A2"] = "学号"
    sheet["B2"] = ""
    buf = io.BytesIO()
    book.save(buf)
    form = store.add_document(ws, "info.xlsx", "template", buf.getvalue())
    src = store.add_document(ws, "me.txt", "source", "姓名：张三\n学号：20230001".encode())

    task1 = store.create_task(ws, "填姓名", form["id"])
    t1 = DocumentTools(store, ws, task1["id"])
    first = t1.fill(
        form["id"],
        [
            Patch(
                address="表1!B1",
                value="张三",
                sources=[Citation(document_id=src["id"], address="line:0/offset:0", quote="张三")],
            )
        ],
    )

    task2 = store.create_task(ws, "继续填", form["id"], base_artifact_id=first["artifact_id"])
    t2 = DocumentTools(store, ws, task2["id"])
    second = t2.fill(
        form["id"],
        [
            Patch(
                address="表1!B1",
                value="张三",
                sources=[Citation(document_id=src["id"], address="line:0/offset:0", quote="张三")],
            ),
            Patch(
                address="表1!B2",
                value="20230001",
                sources=[
                    Citation(document_id=src["id"], address="line:1/offset:0", quote="20230001")
                ],
            ),
        ],
        base_artifact_id=first["artifact_id"],
    )
    assert second["artifact_id"] != first["artifact_id"]

    task3 = store.create_task(ws, "改姓名", form["id"], base_artifact_id=second["artifact_id"])
    t3 = DocumentTools(store, ws, task3["id"])
    src2 = store.add_document(ws, "other.txt", "source", "姓名：李四".encode())
    with pytest.raises(ValueError, match="禁止覆盖"):
        t3.fill(
            form["id"],
            [
                Patch(
                    address="表1!B1",
                    value="李四",
                    sources=[
                        Citation(document_id=src2["id"], address="line:0/offset:0", quote="李四")
                    ],
                )
            ],
            base_artifact_id=second["artifact_id"],
        )


def test_annotations_visible_via_read_document_and_target_lookup(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("anns")["id"]
    src = store.add_document(ws, "note.txt", "source", "姓名：张三".encode())
    task = store.create_task(ws, "测试", None)
    tools = DocumentTools(store, ws, task["id"])
    ann = store.add_annotation(
        ws,
        "document",
        src["id"],
        "page:1",
        "照片太小，请居中",
        page=1,
        bbox={"x": 0.2, "y": 0.2, "w": 0.4, "h": 0.3},
    )
    found = store.annotations_for_targets(ws, [src["id"]])
    assert [item["id"] for item in found] == [ann["id"]]
    assert len(store.annotations_for_targets(ws, [src["id"]], open_only=True)) == 1
    doc_payload = tools.read(src["id"], offset=0, limit=10)
    assert doc_payload["annotations"][0]["content"] == "照片太小，请居中"


def test_fill_template_colon_label_and_replace_text_without_mustache(tmp_path):
    from docx import Document as DocxDocument
    from openpyxl import load_workbook

    store = Store(tmp_path)
    ws = store.create_workspace("natural")["id"]
    src = store.add_document(
        ws, "info.txt", "source", "姓名：刘夫妻\n类别：学科竞赛\n示例：王五".encode()
    )

    doc = DocxDocument()
    doc.add_paragraph("姓名：")
    doc.add_paragraph("申报类别：☐ 学科竞赛  ☐ 发明专利")
    dbuf = io.BytesIO()
    doc.save(dbuf)
    form_docx = store.add_document(ws, "natural.docx", "template", dbuf.getvalue())

    t1 = store.create_task(ws, "填写自然Word表单", form_docx["id"])
    res_docx = DocumentTools(store, ws, t1["id"]).fill(
        form_docx["id"],
        [
            Patch(
                address="paragraph:0",
                value="刘夫妻",
                sources=[
                    Citation(document_id=src["id"], address="line:0/offset:0", quote="刘夫妻")
                ],
            ),
            Patch(
                address="paragraph:1",
                value="☑ 学科竞赛",
                replace_text="☐ 学科竞赛",
                sources=[
                    Citation(document_id=src["id"], address="line:1/offset:0", quote="学科竞赛")
                ],
            ),
        ],
    )
    out_docx = DocxDocument(store.artifact(ws, res_docx["artifact_id"])["path"])
    assert out_docx.paragraphs[0].text == "姓名：刘夫妻"
    assert out_docx.paragraphs[1].text == "申报类别：☑ 学科竞赛  ☐ 发明专利"

    book = Workbook()
    sheet = book.active
    sheet.title = "登记"
    sheet["A1"] = "姓名"
    sheet["B1"] = "如：张三"
    xbuf = io.BytesIO()
    book.save(xbuf)
    form_xlsx = store.add_document(ws, "natural.xlsx", "template", xbuf.getvalue())

    t2 = store.create_task(ws, "替换示例Excel", form_xlsx["id"])
    res_xlsx = DocumentTools(store, ws, t2["id"]).fill(
        form_xlsx["id"],
        [
            Patch(
                address="登记!B1",
                value="王五",
                replace_text="如：张三",
                sources=[Citation(document_id=src["id"], address="line:2/offset:0", quote="王五")],
            )
        ],
    )
    out_book = load_workbook(store.artifact(ws, res_xlsx["artifact_id"])["path"])
    assert out_book["登记"]["B1"].value == "王五"


def test_resolution_receipt_includes_remaining_placeholders():
    from folio.tools.trace import resolution_receipt

    items = [
        {"address": f"paragraph:{i}", "placeholder": "____", "slot_index": i}
        for i in range(10)
    ]
    receipt = resolution_receipt(
        {
            "missing": [],
            "remaining_placeholder_count": 10,
            "remaining_placeholders": items,
            "notices": [],
        }
    )
    assert receipt["remaining_placeholder_count"] == 10
    assert len(receipt["remaining_placeholders"]) == 8
    assert receipt["remaining_placeholders"][0] == {
        "address": "paragraph:0",
        "placeholder": "____",
        "slot_index": 0,
    }


def test_auto_approve_setting_persists_and_bypasses_confirmation(tmp_path):
    from fastapi.testclient import TestClient

    book = Workbook()
    sheet = book.active
    sheet.title = "表1"
    sheet["A1"] = "姓名"
    sheet["B1"] = ""
    buf = io.BytesIO()
    book.save(buf)

    app_default = create_app(
        Settings(data_dir=tmp_path / "s1", api_key=""),
        ScriptedModel(model="local", api_key="dummy", responses=[]),
    )
    with TestClient(app_default) as client:
        assert client.get("/api/settings").json()["auto_approve"] is False
        saved = client.put(
            "/api/settings",
            json={
                "model": "local",
                "base_url": "https://api.example.com/v1",
                "api_key": "",
                "auto_approve": True,
            },
        )
        assert saved.status_code == 200
        assert saved.json()["auto_approve"] is True
        assert client.get("/api/settings").json()["auto_approve"] is True

    # Run a task that calls fill_template with auto_approve=True: must complete without pause.
    data_dir = tmp_path / "s2"
    model = ScriptedModel(model="local", api_key="dummy", responses=[])
    app = create_app(Settings(data_dir=data_dir, api_key="", auto_approve=True), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("auto")["id"]
        src = store.add_document(ws, "me.txt", "source", "姓名：刘夫妻".encode())
        form = store.add_document(ws, "form.xlsx", "template", buf.getvalue())
        model.responses = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_fill_1",
                        "name": "fill_template",
                        "args": {
                            "template_id": form["id"],
                            "patches": [
                                {
                                    "address": "表1!B1",
                                    "value": "刘夫妻",
                                    "sources": [
                                        {
                                            "document_id": src["id"],
                                            "address": "line:0/offset:0",
                                            "quote": "刘夫妻",
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                ],
            ),
            AIMessage(content="已完成填写。"),
        ]
        base = f"/api/workspaces/{ws}"
        task = client.post(
            base + "/tasks",
            json={"instruction": "填表", "template_id": form["id"]},
        ).json()
        done = wait_task(client, base, task["id"])
        assert done["status"] == "completed"
        assert done.get("file_confirmation") in (None, [])
        assert len(done.get("artifacts") or []) == 1








