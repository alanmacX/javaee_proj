import importlib.util
import io
import json
import sys
from pathlib import Path

import httpx
import pytest
from docx import Document
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import load_workbook

from folio.api import create_app
from folio.campus_seed import campus_sample_files
from folio.config import Settings
from folio.documents.docx_read import target_text, word_targets
from folio.documents.tables import generate_summary_table

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify_acceptance.py"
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
    values = ["项目名称", "202611451023", "12000", "2306010123", "13851902301", "LQ2026JS0819"]
    records = [{"field_value": value, "quote": value, "address": "paragraph:1"} for value in values]
    artifacts = [
        ("template_fill", "fill.docx", save_bytes(filled)),
        ("template_fill", "fill.xlsx", save_bytes(xlsx)),
        ("extraction", "extract.json", json.dumps({"fields": records}).encode()),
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


@pytest.mark.parametrize(
    "failure",
    [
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
    ],
)
def test_acceptance_cli_exits_nonzero_on_required_failure(
    acceptance_service,
    tmp_path,
    monkeypatch,
    capsys,
    failure,
):
    acceptance_service["failure"] = failure
    monkeypatch.setattr(acceptance.httpx, "Client", lambda **kwargs: acceptance_service["client"])
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--output", str(tmp_path / "outputs")])
    with pytest.raises(SystemExit) as error:
        acceptance.main()
    assert error.value.code not in (None, 0, "")
    assert "验收失败" in str(error.value)
    assert "验收通过" not in capsys.readouterr().out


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
            self.names.append(json.loads(prompt.split("资料：", 1)[1])["name"])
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


@pytest.mark.parametrize(
    "actual,expected,numeric",
    [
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
    ],
)
def test_accuracy_does_not_count_wrong_numeric_or_identifier_substrings(actual, expected, numeric):
    with pytest.raises(acceptance.AcceptanceFailure, match="准确率低于"):
        acceptance.check_accuracy(
            [{"address": "A1", "text": actual}],
            {"A1": expected},
            "严格字段",
            1.0,
            numbers={"A1"} if numeric else (),
        )


@pytest.mark.parametrize(
    "actual,expected", [("94.0", "94"), (" 12,000.00 ", "12000"), ("9.4e1", "94")]
)
def test_accuracy_normalizes_numeric_formats(actual, expected):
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
