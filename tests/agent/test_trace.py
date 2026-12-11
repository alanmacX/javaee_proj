import io
import json

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from openpyxl import Workbook, load_workbook
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.openai_chat import OpenAICompatibleChat
from folio.services.trace import provider_public_summary
from folio.store import Store
from folio.tools import DocumentTools


def form(store, workspace):
    book = Workbook()
    sheet = book.active
    sheet["A1"] = "Name"
    sheet["B1"] = "{{name}}"
    sheet["B9"] = "Contact"
    sheet["C9"] = "{{phone}}"
    output = io.BytesIO()
    book.save(output)
    book.close()
    return store.add_document(workspace, "form.xlsx", "template", output.getvalue())["id"]


def patch(address, value, quote=None):
    return {
        "address": address,
        "value": value,
        "sources": [
            {
                "document_id": "task_input",
                "address": "request",
                "quote": quote or value,
            }
        ],
    }


def test_registered_tool_errors_are_actual_error_messages_with_repair_details(tmp_path, caplog):
    store = Store(tmp_path)
    ws = store.create_workspace("Trace")["id"]
    template = form(store, ws)
    task = store.create_task(ws, "Name PrivateAlpha", template)["id"]
    tool = next(t for t in DocumentTools(store, ws, task).as_tools() if t.name == "fill_template")
    args = {"template_id": template, "patches": [patch("Sheet!B1", "PrivateAlpha")]}

    def invoke(extra, number):
        message = tool.invoke(
            {
                "type": "tool_call",
                "name": "fill_template",
                "id": str(number),
                "args": {**args, **extra},
            }
        )
        assert isinstance(message, ToolMessage)
        return message, json.loads(message.content)

    first, payload = invoke(
        {
            "missing_items": [
                {"description": "Contact needed", "targets": [{"address": "Sheet!C9"}]},
                {"description": "Contact needed", "targets": [{"address": "Sheet!C9"}]},
            ],
        },
        1,
    )
    assert first.status == "error"
    assert payload["error_info"]["code"] == "duplicate_missing_item"
    assert store.artifacts(ws, task) == []
    second, payload = invoke(
        {
            "missing_items": [
                {
                    "description": "Contact needed",
                    "targets": [{"address": "Sheet!C9", "placeholder": "Contact"}],
                }
            ],
        },
        2,
    )
    assert second.status == "error"
    assert payload["error_info"]["path"][-1] == "placeholder"
    assert payload["error_info"]["slots"] == [{"slot_index": 0, "placeholder": "{{phone}}"}]
    assert store.artifacts(ws, task) == []
    third, receipt = invoke(
        {
            "missing_items": [
                {
                    "description": "Contact needed",
                    "targets": [{"address": "Sheet!C9"}],
                }
            ]
        },
        3,
    )
    assert third.status == "success"
    assert receipt["written_count"] == 1
    assert receipt["missing"] == ["Contact needed"] and receipt["missing_count"] == 1
    rows = store.events(ws, task)
    starts = [row["payload"] for row in rows if row["kind"] == "tool_start"]
    assert [row["attempt"] for row in starts] == [1, 2, 3]
    assert starts[1]["retry_of"] == starts[0]["call_id"]
    assert starts[2]["retry_of"] == starts[1]["call_id"]
    end = next(row["payload"] for row in rows if row["kind"] == "tool_end")
    assert end["written_count"] == 1
    assert {check["code"] for check in end["validation"]} == {"citations", "types", "readback"}
    serialized = json.dumps(rows, ensure_ascii=False)
    assert (
        "PrivateAlpha" not in serialized
        and '"quote"' not in serialized
        and '"value"' not in serialized
    )
    assert "PrivateAlpha" not in caplog.text


def test_citation_repair_links_attempts_without_publishing_private_text(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Trace")["id"]
    template = form(store, ws)
    task = store.create_task(ws, "PrivateAlpha", template)["id"]
    tool = next(t for t in DocumentTools(store, ws, task).as_tools() if t.name == "fill_template")

    def invoke(call_id, item):
        return tool.invoke({
            "type": "tool_call", "name": "fill_template", "id": call_id,
            "args": {"template_id": template, "patches": [item]},
        })

    invalid = patch("Sheet!B1", "PrivateAlpha")
    invalid["sources"][0]["address"] = "wrong"
    message = invoke("first", invalid)
    assert json.loads(message.content)["error_info"]["code"] == "citation_address_not_found"
    assert not store.artifacts(ws, task)
    assert invoke("fixed", patch("Sheet!B1", "PrivateAlpha")).status == "success"
    rows = store.events(ws, task)
    rejection = next(row["payload"] for row in rows if row["kind"] == "tool_error")
    success = next(row["payload"] for row in rows if row["kind"] == "tool_end")
    assert rejection["error_info"]["code"] == "citation_address_not_found"
    assert success["retry_of"] == rejection["call_id"]
    assert "PrivateAlpha" not in json.dumps(rows, ensure_ascii=False)


def test_schema_rejection_records_error_without_echoing_invalid_input(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Schema")["id"]
    task = store.create_task(ws, "Run", None)["id"]
    tool = next(t for t in DocumentTools(store, ws, task).as_tools() if t.name == "fill_template")
    message = tool.invoke(
        {
            "type": "tool_call",
            "name": "fill_template",
            "id": "schema",
            "args": {
                "template_id": "unused",
                "patches": [{**patch("Sheet!A1", "text"), "value": {"secret": "private-body"}}],
            },
        }
    )
    assert message.status == "error"
    error = json.loads(message.content)["error_info"]
    assert error["code"] == "schema_validation"
    assert error["path"][:3] == ["patches", 0, "value"]
    rows = store.events(ws, task)
    assert [row["kind"] for row in rows] == ["tool_error"]
    assert "private-body" not in message.content and "private-body" not in json.dumps(rows)


def test_model_receipt_file_card_and_trace_share_the_resolution_state(tmp_path):
    model = ScriptedModel(model="local", api_key="dummy", responses=[])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Resolution")["id"]
        other = store.create_workspace("Other")["id"]
        conversation = store.create_conversation(ws, "Form")["id"]
        template = form(store, ws)
        source = store.add_document(ws, "supplement.txt", "source", b"Contact: 5550102")["id"]
        base = f"/api/workspaces/{ws}"
        model.responses = [
            call(
                "fill_template",
                {
                    "template_id": template,
                    "patches": [patch("Sheet!B1", "Alpha")],
                    "missing_items": [
                        {"description": "Contact decision", "targets": [{"address": "Sheet!C9"}]}
                    ],
                    "notices": ["Historical context"],
                },
                1,
            ),
            AIMessage(content="Initial output"),
        ]
        first = client.post(
            base + "/tasks",
            json={
                "instruction": "Name Alpha",
                "conversation_id": conversation,
            },
        ).json()["id"]
        done = wait_task(client, base, first)
        assert done["status"] == "completed"
        original_id = done["artifacts"][0]["id"]
        model.responses.extend(
            [
                call(
                    "fill_template",
                    {
                        "template_id": template,
                        "base_artifact_id": original_id,
                        "patches": [
                            {
                                "address": "Sheet!C9",
                                "value": "5550102",
                                "sources": [
                                    {
                                        "document_id": source,
                                        "address": "line:0/offset:0",
                                        "quote": "Contact: 5550102",
                                    }
                                ],
                            }
                        ],
                        "notices": [],
                    },
                    2,
                ),
                AIMessage(content="The verified issue is resolved"),
            ]
        )
        second = client.post(
            base + "/tasks",
            json={
                "instruction": "Use the supplement",
                "conversation_id": conversation,
            },
        ).json()["id"]
        final = wait_task(client, base, second)
        assert final["status"] == "completed"
        assert store.task(ws, second)["supplementary_document_ids"] == []
        report = final["artifacts"][0]["report"]
        assert report["missing"] == [] and len(report["resolved_this_run"]) == 1
        assert report["resolved_this_run"][0]["method"] == "verified_current_source"
        assert report["notices"] == [] and len(report["notices_history"]) == 1
        received = json.loads(model.tool_results[-1][-1][2])
        assert received["missing_count"] == 0 and received["resolved_count"] == 1
        history = client.get(f"{base}/conversations/{conversation}").json()
        card = history["tasks"][-1]["artifacts"][0]["report"]
        assert card["missing"] == [] and len(card["resolved_this_run"]) == 1
        events = client.get(f"{base}/tasks/{second}/events").json()
        completed = next(row["payload"] for row in events if row["kind"] == "tool_end")
        assert completed["receipt"]["missing_count"] == 0
        assert completed["receipt"]["resolved_count"] == 1
        assert any(ref["id"] == source and ref["available"] for ref in completed["refs"])
        assert "5550102" not in json.dumps(completed)
        assert client.get(f"/api/workspaces/{other}/tasks/{second}/events").status_code == 404
        book = load_workbook(io.BytesIO(client.get(final["artifacts"][0]["download_url"]).content))
        assert book.active["C9"].value == "5550102"
        book.close()


def test_empty_reply_fails_after_successful_search_and_read(tmp_path):
    model = ScriptedModel(model="local", api_key="dummy", responses=[])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Search")["id"]
        conversation = store.create_conversation(ws, "Sources")["id"]
        source = store.add_document(
            ws, "notes.txt", "source", b"Lead\nNeedle private value"
        )["id"]
        base = f"/api/workspaces/{ws}"
        model.responses = [
            call("search_sources", {"queries": ["Needle"]}, 1).model_copy(
                update={"content": "正在查找资料"}
            ),
            call("read_document", {"document_id": source, "offset": 1, "limit": 1}, 2),
            call("search_sources", {"queries": ["Unmatched"]}, 3),
            AIMessage(content="", response_metadata={"finish_reason": "stop"}),
        ]
        request = {"instruction": "Check the notes", "conversation_id": conversation}
        task = client.post(f"{base}/tasks", json=request).json()["id"]
        final = wait_task(client, base, task)
        assert final["status"] == "failed" and final["result"] is None
        assert final["error"] == "模型未返回最终回复，请重试。"
        events = client.get(f"{base}/tasks/{task}/events").json()
        search, read, empty_search = [row["payload"] for row in events if row["kind"] == "tool_end"]
        expected = {
            "id": source, "kind": "document", "address": "line:1/offset:0",
            "label": "notes.txt", "available": True,
        }
        assert search["summary"] == "命中 1 处" and search["hit_count"] == 1
        assert search["refs"] == read["refs"] == [expected]
        assert read["summary"] == "notes.txt · 第 2 行" and read["block_count"] == 1
        assert empty_search["hit_count"] == 0 and empty_search["refs"] == []
        assert "private value" not in json.dumps(events)
        assert any(row["kind"] == "assistant_message" for row in events)

        model.responses.append(AIMessage(content=[{"type": "text", "text": "Found it."}]))
        request["instruction"] = "Check again"
        replay = client.post(f"{base}/tasks", json=request).json()["id"]
        assert wait_task(client, base, replay)["result"]["message"] == "Found it."
        assert model.inputs[-1] == ["Check again"]


def test_truncated_reply_retains_generated_file_as_partial(tmp_path):
    model = ScriptedModel(model="local", api_key="dummy", responses=[])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        ws = app.state.store.create_workspace("Partial")["id"]
        template = form(app.state.store, ws)
        model.responses = [
            call("fill_template", {"template_id": template, "patches": [
                patch("Sheet!B1", "Alpha"),
            ]}, 1),
            AIMessage(content=" ", response_metadata={"finish_reason": "length"}),
        ]
        base = f"/api/workspaces/{ws}"
        task = client.post(f"{base}/tasks", json={"instruction": "Name Alpha"}).json()["id"]
        final = wait_task(client, base, task)
        assert final["status"] == "failed"
        assert "输出长度上限" in final["error"]
        assert len(final["artifacts"]) == 1 and final["artifacts"][0]["report"]["partial"]
        assert client.get(final["artifacts"][0]["download_url"]).is_success


def test_cleared_intermediate_refs_and_foreign_refs_are_not_clickable(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Steps")["id"]
        other = store.create_workspace("Other")["id"]
        template = form(store, ws)
        task = store.create_task(ws, "Name Alpha; Phone 5550102", template)["id"]
        tool = next(
            t for t in DocumentTools(store, ws, task).as_tools() if t.name == "fill_template"
        )
        first = tool.invoke({"template_id": template, "patches": [patch("Sheet!B1", "Alpha")]})
        last = tool.invoke(
            {
                "template_id": template,
                "base_artifact_id": first["artifact_id"],
                "patches": [patch("Sheet!C9", "5550102")],
            }
        )
        store.finish_task(ws, task, "completed")
        secret = store.add_document(other, "private.txt", "source", b"private")["id"]
        store.event(ws, task, "tool_error", {"refs": [{"kind": "document", "id": secret}]})
        events = client.get(f"/api/workspaces/{ws}/tasks/{task}/events").json()
        refs = [ref for row in events for ref in row["payload"].get("refs", [])]
        assert all(not ref["available"] for ref in refs if ref["id"] == first["artifact_id"])
        assert any(ref["available"] for ref in refs if ref["id"] == last["artifact_id"])
        foreign_ref = next(ref for ref in refs if ref["id"] == secret)
        assert not foreign_ref["available"] and "label" not in foreign_ref


def test_only_explicit_provider_public_summary_is_exposed():
    settings = Settings(api_key="private-provider-secret", base_url="https://provider.example/v1")
    assert (
        provider_public_summary(
            AIMessage(
                content="Done",
                additional_kwargs={
                    "reasoning_content": "Private chain",
                    "reasoning": "Private thoughts",
                },
            ),
            settings,
        )
        is None
    )
    assert (
        provider_public_summary(
            AIMessage(
                content="Done",
                additional_kwargs={
                    "public_summary": {"text": "Unlabeled", "source": "model_guess"},
                },
            ),
            settings,
        )
        is None
    )
    public = provider_public_summary(
        AIMessage(
            content="Done",
            additional_kwargs={
                "reasoning_content": "Private chain",
                "public_summary": {
                    "text": "Public explanation private-provider-secret",
                    "source": "provider_public_summary",
                },
            },
        ),
        settings,
    )
    assert (
        public["provider"] == "provider.example" and public["source"] == "provider_public_summary"
    )
    assert "private-provider-secret" not in public["text"] and "Private chain" not in str(public)


def test_deepseek_adapter_keeps_public_summary_separate_from_reasoning():
    model = OpenAICompatibleChat(model="local", api_key="dummy")
    result = model._create_chat_result(
        {
            "id": "test",
            "model": "local",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": "Done",
                        "reasoning_content": "Private chain",
                        "public_summary": {
                            "text": "Public explanation",
                            "source": "provider_public_summary",
                        },
                    },
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
    )
    message = result.generations[0].message
    assert message.additional_kwargs["reasoning_content"] == "Private chain"
    assert provider_public_summary(message, Settings(api_key=""))["text"] == "Public explanation"


def test_public_summary_stream_handles_repeated_or_first_only_source_markers():
    model = OpenAICompatibleChat(model="local", api_key="dummy")
    for repeated in (False, True):
        chunks = []
        for index, text in enumerate(("Public ", "explanation")):
            summary = {"text": text}
            if index == 0 or repeated:
                summary["source"] = "provider_public_summary"
            converted = model._convert_chunk_to_generation_chunk(
                {
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "", "public_summary": summary},
                            "finish_reason": None,
                        }
                    ]
                },
                AIMessageChunk,
                {},
            )
            chunks.append(converted.message)
        assert (
            provider_public_summary(chunks[0] + chunks[1], Settings(api_key=""))["text"]
            == "Public explanation"
        )


def test_specialist_reviewer_propagates_error_tool_status(tmp_path):
    model = ScriptedModel(
        model="local",
        api_key="dummy",
        responses=[
            call("task", {"subagent_type": "template-reviewer", "description": "Review"}, 1),
            call("read_document", {"offset": -1}, 2),
            AIMessage(content="Invalid offset was rejected"),
            AIMessage(content="Done"),
        ],
    )
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        ws = app.state.store.create_workspace("Reviewer")["id"]
        template = form(app.state.store, ws)
        base = f"/api/workspaces/{ws}"
        task = client.post(
            base + "/tasks", json={"instruction": "Review", "template_id": template}
        ).json()
        assert wait_task(client, base, task["id"])["status"] == "completed"
        assert (
            next(result for result in model.tool_results[2] if result[0] == "read_document")[1]
            == "error"
        )
