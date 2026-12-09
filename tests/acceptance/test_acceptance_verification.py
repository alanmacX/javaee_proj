import importlib.util
import io
import json
import sys
from pathlib import Path

import httpx
import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.shared import Pt
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import load_workbook

from folio.api import create_app
from folio.campus_seed import campus_sample_files
from folio.config import Settings
from folio.documents import parse
from folio.documents.docx_read import target_text, word_targets
from folio.documents.tables import generate_summary_table
from folio.documents.word_text import apply_paragraph_style, set_east_asia_font

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_acceptance.py"
SPEC = importlib.util.spec_from_file_location("acceptance_verification", SCRIPT)
acceptance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(acceptance)


def save_bytes(document):
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


@pytest.fixture
def acceptance_service(tmp_path):
    files, _ = campus_sample_files()
    docs = [
        {"id": str(index), "name": name, "role": role}
        for index, (name, role, _) in enumerate(files)
    ]
    source_blocks = {}
    for index, (name, role, content) in enumerate(files):
        if role != "source":
            continue
        path = tmp_path / name
        path.write_bytes(content)
        source_blocks[str(index)] = parse(path)
    filled = Document(io.BytesIO(files[4][2]))
    targets = dict(word_targets(filled))
    for address, text in acceptance.EXPECTED_DOCX_VALUES.items():
        targets[address].text = text
    xlsx = load_workbook(io.BytesIO(files[5][2]))
    for address, value in {
        "E2": "202611451023",
        "B3": "陈明远",
        "B6": "高焱",
        "C6": "2306010123",
        "E6": 94,
        "B7": "蒋徐杰",
        "C7": "2306010124",
        "E7": 95,
    }.items():
        xlsx.active[address] = value
    edited = Document(io.BytesIO(files[0][2]))
    for paragraph in edited.paragraphs:
        paragraph.text = paragraph.text.replace("文档助手原型", "Folio 个人文档工作台")
    edited.paragraphs[0].alignment = 1
    edited.paragraphs[0].runs[0].bold = True
    apply_paragraph_style(edited.paragraphs[0], font_name="黑体", font_size=16, bold=True)
    for paragraph in edited.paragraphs[1:]:
        apply_paragraph_style(
            paragraph, font_name="宋体", font_size=12, line_spacing=1.5, first_line_indent_chars=2
        )
    summary = tmp_path / "summary.xlsx"
    generate_summary_table(
        summary,
        "汇总表",
        ["姓名", "学号", "JavaEE成绩"],
        [
            ["高焱", "2306010123", 94],
            ["蒋徐杰", "2306010124", 95],
        ],
    )
    records, fields = [], []
    for label, (dtype, value) in acceptance.EXPECTED_EXTRACTIONS.items():
        document_id, block = next(
            (document_id, block)
            for document_id, blocks in source_blocks.items()
            for block in blocks
            if value in block["text"]
        )
        sources = [{"document_id": document_id, "quote": value, "address": block["address"]}]
        records.append(
            {
                "field_name": label,
                "field_value": value,
                "data_type": dtype,
                "task_id": "2",
                "artifact_id": "2",
                **sources[0],
            }
        )
        fields.append({"address": label, "value": value, "data_type": dtype, "sources": sources})
    artifacts = [
        ("template_fill", "fill.docx", save_bytes(filled)),
        ("template_fill", "fill.xlsx", save_bytes(xlsx)),
        ("extraction", "extract.json", json.dumps({"fields": fields}).encode()),
        ("generated_table", "summary.xlsx", summary.read_bytes()),
        ("document_edit", "edit.docx", save_bytes(edited)),
    ]
    xlsx.close()
    state = {"failure": None, "submitted": [], "downloaded": []}

    def respond(request):
        path = request.url.path
        failure = state["failure"]
        if path == "/health":
            data = {"model_configured": True}
        elif path == "/api/workspaces":
            data = {"id": "space"}
        elif path.endswith("/seed"):
            data = {"added_sources": 4, "added_templates": 2}
        elif path.endswith("/documents"):
            data = docs
        elif "/documents/" in path:
            blocks = source_blocks[path.rsplit("/", 1)[1]]
            data = {
                "blocks": [
                    block for block in blocks if block["address"] == request.url.params["address"]
                ]
            }
        elif path.endswith("/memories"):
            data = []
        elif path.endswith("/classify"):
            data = {"id": "classification"}
        elif "/classify/" in path:
            data = {
                "status": "failed" if failure == "classify" else "completed",
                "items": [
                    {
                        "document_id": doc["id"],
                        "recognition_source": ("结构识别" if failure == "fallback" else "语义识别"),
                    }
                    for doc in docs
                ],
            }
        elif path.endswith("/tasks"):
            state["submitted"].append(json.loads(request.content))
            data = {"id": str(len(state["submitted"]) - 1)}
        elif "/tasks/" in path:
            index = int(path.rsplit("/", 1)[1])
            kind, name, _ = artifacts[index]
            stage = ["word", "excel", "extraction", "summary", "edit"][index]
            data = {
                "id": str(index),
                "status": "failed" if failure == stage else "completed",
                "artifacts": [
                    {
                        "id": str(index),
                        "name": name,
                        "download_url": f"/download/{index}",
                        "report": {
                            "kind": kind,
                            "operations": [] if failure == "operations" else ["编辑"],
                        },
                    }
                ],
            }
        elif "/artifacts/" in path:
            data = {
                "blocks": []
                if failure == "accuracy"
                else [
                    {"address": address, "text": target_text(target)}
                    for address, target in word_targets(filled)
                ]
            }
        elif path.endswith("/extractions"):
            data = [] if failure == "empty_extraction" else records
            if failure == "extraction_prefix":
                data = [{**row, "field_value": "9" + row["field_value"]} for row in records]
            if failure == "extraction_labels":
                data = [{**row, "field_name": "未区分字段"} for row in records]
            if failure == "extraction_type":
                data = [{**row, "data_type": "text"} for row in records]
            if failure == "extraction_quote":
                data = [{**row, "quote": "unrelated quote"} for row in records]
        elif path.startswith("/download/"):
            index = int(path.rsplit("/", 1)[1])
            state["downloaded"].append(index)
            if failure == "download":
                return httpx.Response(404, content=b"not found")
            raw = artifacts[index][2]
            if failure == "download_accuracy" and index == 0:
                raw = files[4][2]
            if failure == "summary_content" and index == 3:
                raw = files[5][2]
            if failure == "edit_content" and index == 4:
                raw = files[0][2]
            if failure in {"title_font", "body_spacing", "body_indent", "body_font"} and index == 4:
                document = Document(io.BytesIO(raw))
                if failure == "title_font":
                    set_east_asia_font(document.paragraphs[0].runs[0], "宋体")
                elif failure == "body_spacing":
                    document.paragraphs[1].paragraph_format.line_spacing = None
                elif failure == "body_indent":
                    document.paragraphs[1].paragraph_format.first_line_indent = None
                else:
                    set_east_asia_font(document.paragraphs[1].runs[0], "黑体")
                raw = save_bytes(document)
            if failure == "wrong_scores" and index == 1:
                workbook = load_workbook(io.BytesIO(raw))
                workbook.active["E6"] = 194
                workbook.active["E7"] = 195
                raw = save_bytes(workbook)
                workbook.close()
            return httpx.Response(200, content=raw)
        else:
            raise AssertionError(f"Unexpected request: {request.method} {path}")
        return httpx.Response(200, json=data)

    state["client"] = httpx.Client(
        base_url="http://acceptance.test", transport=httpx.MockTransport(respond)
    )
    yield state
    state["client"].close()


def test_acceptance_executes_all_modules_and_validates_downloads(
    acceptance_service, tmp_path, capsys
):
    acceptance.run_acceptance(acceptance_service["client"], tmp_path / "outputs")
    assert len(acceptance_service["submitted"]) == 5
    assert acceptance_service["submitted"][3]["clear_template"] is True
    assert set(acceptance_service["downloaded"]) == set(range(5))
    assert len(list((tmp_path / "outputs").iterdir())) == 5
    assert "验收通过" in capsys.readouterr().out


def test_acceptance_cli_exits_nonzero_on_required_failure(
    acceptance_service,
    tmp_path,
    monkeypatch,
    capsys,
):
    failures = [
        "classify",
        "fallback",
        "word",
        "excel",
        "extraction",
        "empty_extraction",
        "edit",
        "operations",
        "accuracy",
        "download_accuracy",
        "summary",
        "summary_content",
        "edit_content",
        "download",
        "wrong_scores",
        "extraction_prefix",
        "extraction_labels",
        "extraction_type",
        "extraction_quote",
        "title_font",
        "body_spacing",
        "body_indent",
        "body_font",
    ]
    class _ReusableClient:
        def __enter__(self):
            return acceptance_service["client"]

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(acceptance.httpx, "Client", lambda **kwargs: _ReusableClient())
    for index, failure in enumerate(failures):
        acceptance_service["submitted"].clear()
        acceptance_service["downloaded"].clear()
        acceptance_service["failure"] = failure
        monkeypatch.setattr(
            sys, "argv", [str(SCRIPT), "--output", str(tmp_path / f"outputs_{index}")]
        )
        with pytest.raises(SystemExit) as error:
            acceptance.main()
        assert error.value.code not in (None, 0, ""), failure
        assert "验收失败" in str(error.value), failure
        assert "验收通过" not in capsys.readouterr().out, failure


def test_acceptance_rejects_task_above_latency_limit(acceptance_service, monkeypatch):
    ticks = iter([0, 0, 0, 91])
    monkeypatch.setattr(acceptance.time, "monotonic", lambda: next(ticks))
    with pytest.raises(acceptance.AcceptanceFailure, match="超过 90s"):
        acceptance.completed_task(
            acceptance_service["client"], "/api/workspaces/space", "填表", "填表", 90
        )


@pytest.mark.parametrize("fallback", [False, True])
def test_acceptance_preparation_uses_real_seed_documents_and_classification(tmp_path, fallback):
    class SemanticModel:
        def __init__(self):
            self.names = []

        def invoke(self, prompt):
            text = (
                prompt
                if isinstance(prompt, str)
                else "\n".join(getattr(m, "content", str(m)) for m in prompt)
            )
            self.names.append(json.loads(text.split("资料：", 1)[1])["name"])
            if fallback:
                raise TimeoutError("offline failure")
            return AIMessage(
                content=json.dumps(
                    {
                        "doc_type": "验收资料",
                        "data_types": ["文本"],
                        "summary": "离线语义分类成功",
                    },
                    ensure_ascii=False,
                )
            )

    model = SemanticModel()
    with TestClient(create_app(Settings(data_dir=tmp_path), model=model)) as client:
        if fallback:
            with pytest.raises(acceptance.AcceptanceFailure, match="结构识别降级"):
                acceptance.prepare_workspace(client, 10)
            workspace = client.get("/api/workspaces").json()[0]["id"]
            base = f"/api/workspaces/{workspace}"
        else:
            base, templates, _ = acceptance.prepare_workspace(client, 10)
            assert set(templates) == {".xlsx", ".docx"}
        docs = client.get(base + "/documents").json()
        memories = client.get(base + "/memories").json()
        assert len(docs) == 8
        assert len(memories) == 2
        memory_ids = {item["document_id"] for item in memories}
        assert set(model.names) == {doc["name"] for doc in docs if doc["id"] not in memory_ids}
        assert len(model.names) == 6


def test_accuracy_numeric_and_identifier_rules():
    for actual, expected, numeric in [
        ("194", "94", True),
        ("195", "95", True),
        ("112000", "12000", True),
        ("94.1", "94", True),
        ("9,4", "94", True),
        ("94 points", "94", True),
        ("x202611451023", "202611451023", False),
        ("2026114510230", "202611451023", False),
        ("013851902301", "13851902301", False),
        ("13851902301 extra", "13851902301", False),
        ("00012", "0012", False),
    ]:
        with pytest.raises(acceptance.AcceptanceFailure, match="准确率低于"):
            acceptance.check_accuracy(
                [{"address": "A1", "text": actual}],
                {"A1": expected},
                "严格字段",
                1.0,
                numbers={"A1"} if numeric else (),
            )
    for actual, expected in [("94.0", "94"), (" 12,000.00 ", "12000"), ("9.4e1", "94")]:
        acceptance.check_accuracy(
            [{"address": "A1", "text": actual}],
            {"A1": expected},
            "数值字段",
            1.0,
            numbers={"A1"},
        )


def test_only_explicit_descriptive_fields_allow_fragment_matching():
    blocks = [{"address": "paragraph:1", "text": "金陵科技学院软件工程学院"}]
    acceptance.check_accuracy(
        blocks, {"paragraph:1": "软件工程学院"}, "描述", 1.0, fragments={"paragraph:1"}
    )
    with pytest.raises(acceptance.AcceptanceFailure):
        acceptance.check_accuracy(blocks, {"paragraph:1": "软件工程学院"}, "完整文本", 1.0)


def test_word_effective_format_accepts_inherited_styles_and_checks_direct_overrides():
    document = Document()
    title = document.add_paragraph("主标题")
    body = document.add_paragraph("正文内容")
    title_style = document.styles.add_style("Acceptance Title", WD_STYLE_TYPE.PARAGRAPH)
    set_east_asia_font(title_style, "黑体")
    title_style.font.size = Pt(16)
    title_style.font.bold = True
    title_style.paragraph_format.alignment = 1
    title.style = title_style
    body_base = document.styles.add_style("Acceptance Body Base", WD_STYLE_TYPE.PARAGRAPH)
    set_east_asia_font(body_base, "宋体")
    body_base.font.size = Pt(12)
    body_base.paragraph_format.line_spacing = 1.5
    body_base.paragraph_format.first_line_indent = Pt(24)
    body_style = document.styles.add_style("Acceptance Body", WD_STYLE_TYPE.PARAGRAPH)
    body_style.base_style = body_base
    body.style = body_style
    acceptance.check_word_format(Document(io.BytesIO(save_bytes(document))))
    title.runs[0].bold = False
    with pytest.raises(acceptance.AcceptanceFailure, match="加粗"):
        acceptance.check_word_format(Document(io.BytesIO(save_bytes(document))))
    title.runs[0].bold = None
    set_east_asia_font(body.runs[0], "黑体")
    with pytest.raises(acceptance.AcceptanceFailure, match="有效字体"):
        acceptance.check_word_format(Document(io.BytesIO(save_bytes(document))))


@pytest.mark.parametrize(
    "member", ["蒋徐杰", "蒋徐杰（学号 12306010124）", "蒋徐杰（学号 23060101240）"]
)
def test_composite_word_field_requires_complete_member_identifier(member):
    address = "table:0/row:4/cell:1"
    with pytest.raises(acceptance.AcceptanceFailure):
        acceptance.check_accuracy(
            [{"address": address, "text": member}],
            {address: acceptance.EXPECTED_DOCX_VALUES[address]},
            "成员及学号",
            1,
            components=acceptance.DOCX_COMPONENTS,
        )
