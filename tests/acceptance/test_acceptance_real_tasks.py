import json

import pytest
from acceptance.test_acceptance_verification import acceptance
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from workflow_support import ScriptedModel, call

from folio.api import create_app
from folio.config import Settings


@pytest.mark.parametrize("fault", [None, "field_names", "partial_format"])
def test_acceptance_runs_real_seed_agent_tools_ledger_and_downloads(tmp_path, fault, capsys):
    class AcceptanceModel(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if not kwargs.get("tools"):
                response = AIMessage(
                    content=json.dumps(
                        {
                            "doc_type": "验收资料",
                            "data_types": ["文本"],
                            "summary": "离线语义识别",
                        },
                        ensure_ascii=False,
                    )
                )
                return ChatResult(generations=[ChatGeneration(message=response)])
            store = app.state.store
            workspace = store.workspaces()[0]["id"]
            task = store.active_tasks(workspace)[0]
            documents = store.documents(workspace, include_memory_documents=False)
            sources = [
                store.document(workspace, doc["id"]) for doc in documents if doc["role"] == "source"
            ]
            last_human = max(
                index for index, message in enumerate(messages) if message.type == "human"
            )
            receipts = [message for message in messages[last_human + 1 :] if message.type == "tool"]

            def cite(value):
                doc, block = next(
                    (doc, block)
                    for doc in sources
                    for block in doc["blocks"]
                    if str(value) in block["text"]
                )
                return {"document_id": doc["id"], "address": block["address"], "quote": str(value)}

            def patch(address, value, dtype="text"):
                return {
                    "address": address,
                    "value": value,
                    "data_type": dtype,
                    "sources": [cite(value)],
                }

            if task["template_id"] and not receipts:
                form = store.document(workspace, task["template_id"], with_blocks=False)
                if form["name"].endswith(".docx"):
                    values = {
                        **acceptance.EXPECTED_DOCX_VALUES,
                        "table:0/row:1/cell:1": "省级大学生创新创业训练计划项目",
                        "table:0/row:4/cell:3": "江宁校区科技楼 A406",
                    }
                    patches = [
                        patch(
                            address,
                            int(value) if address in acceptance.DOCX_NUMBERS else value,
                            "number" if address in acceptance.DOCX_NUMBERS else "text",
                        )
                        for address, value in values.items()
                    ]
                else:
                    values = {
                        "E2": "202611451023",
                        "B3": "陈明远",
                        "B6": "高焱",
                        "C6": "2306010123",
                        "E6": 94,
                        "B7": "蒋徐杰",
                        "C7": "2306010124",
                        "E7": 95,
                    }
                    patches = [
                        patch(
                            "竞赛报名与学分认定!" + address,
                            value,
                            "number" if isinstance(value, int) else "text",
                        )
                        for address, value in values.items()
                    ]
                response = call(
                    "fill_template", {"template_id": form["id"], "patches": patches}, "fill"
                )
            elif "保存入库" in task["request"] and not receipts:
                fields = [
                    patch(name, int(value) if dtype == "number" else value, dtype)
                    for name, (dtype, value) in acceptance.EXPECTED_EXTRACTIONS.items()
                ]
                if fault == "field_names":
                    for field in fields:
                        field["address"] = "未区分字段"
                response = call(
                    "save_extraction", {"title": "验收提取", "fields": fields}, "extract"
                )
            elif "汇总表" in task["request"] and not receipts:
                rows = []
                for name, number, score in [
                    ("高焱", "2306010123", 94),
                    ("蒋徐杰", "2306010124", 95),
                ]:
                    citations = [cite(value) for value in (name, number, score)]
                    rows.append(
                        {
                            "values": [name, number, score],
                            "sources": citations,
                            "cell_sources": {
                                str(i): [source] for i, source in enumerate(citations)
                            },
                        }
                    )
                response = call(
                    "generate_table",
                    {
                        "title": "成绩汇总",
                        "columns": ["姓名", "学号", "JavaEE成绩"],
                        "rows": rows,
                        "format": "xlsx",
                    },
                    "summary",
                )
            elif "替换" in task["request"] and len(receipts) < 2:
                source = next(doc for doc in documents if doc["name"].endswith("进展报告.docx"))
                if not receipts:
                    args = {
                        "document_id": source["id"],
                        "old": "文档助手原型",
                        "new": "Folio 个人文档工作台",
                        "scope": "title",
                        "alignment": "center",
                        "bold": True,
                    }
                    if fault != "partial_format":
                        args.update(font_name="黑体", font_size=16)
                    response = call("edit_document", args, "edit-title")
                elif fault == "partial_format":
                    response = AIMessage(content="已完成。")
                else:
                    artifact_id = json.loads(receipts[-1].content)["artifact_id"]
                    response = call(
                        "edit_document",
                        {
                            "document_id": source["id"],
                            "base_artifact_id": artifact_id,
                            "scope": "body",
                            "font_name": "宋体",
                            "font_size": 12,
                            "line_spacing": 1.5,
                            "first_line_indent_chars": 2,
                        },
                        "edit-body",
                    )
            else:
                response = AIMessage(content="已完成。")
            return ChatResult(generations=[ChatGeneration(message=response)])

    app = create_app(
        Settings(data_dir=tmp_path / "data"),
        model=AcceptanceModel(model="offline", api_key="local-test"),
    )
    with TestClient(app) as client:
        if fault:
            expected = "字段名称" if fault == "field_names" else "有效字体"
            with pytest.raises(acceptance.AcceptanceFailure, match=expected):
                acceptance.run_acceptance(client, tmp_path / "outputs", max_seconds=30)
            assert "验收通过" not in capsys.readouterr().out
        else:
            acceptance.run_acceptance(client, tmp_path / "outputs", max_seconds=30)
            assert len(list((tmp_path / "outputs").iterdir())) == 5
            assert "验收通过" in capsys.readouterr().out
