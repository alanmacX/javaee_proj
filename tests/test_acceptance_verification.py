import importlib.util
import io
import json
import sys
from pathlib import Path

import httpx
import pytest
from docx import Document
from openpyxl import load_workbook

from folio.campus_seed import campus_sample_files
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
    for address, text in acceptance.EXPECTED_DOCX_SUBSTRINGS.items():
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
