import json

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from folio.agent import _task_model
from folio.config import Settings


@pytest.mark.parametrize(
    ("url", "thinking", "wire_thinking"),
    [
        ("https://api.deepseek.com/v1", "low", None),
        ("https://api.openai.com/v1", "default", None),
        ("https://api.openai.com/v1", "medium", None),
        ("https://api.openai.com/v1", "high", None),
        ("https://api.deepseek.com/v1", "enabled", {"type": "enabled"}),
        ("https://models.example.test/v1", "disabled", {"type": "disabled"}),
        ("http://127.0.0.1:11434/v1", "default", None),
    ],
)
def test_task_model_applies_runtime_settings(url, thinking, wire_thinking):
    model = _task_model(
        Settings(
            model="test-model",
            api_key="test",
            base_url=url,
            model_timeout=37,
            max_input_tokens=32000,
            max_output_tokens=4096,
            max_retries=3,
            thinking_mode=thinking,
        )
    )
    assert model.profile == {"max_input_tokens": 32000, "max_output_tokens": 4096}
    assert model.root_client.timeout == 37
    assert model.root_client.max_retries == 3
    payload = model._get_request_payload([HumanMessage(content="question")])
    assert payload.get("extra_body", {}).get("thinking") == wire_thinking
    expected_effort = thinking if thinking in {"low", "medium", "high"} else None
    assert payload.get("reasoning_effort") == expected_effort
    token_keys = {"max_tokens", "max_completion_tokens"} & payload.keys()
    assert len(token_keys) == 1 and payload[next(iter(token_keys))] == 4096


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("thinking", ["enabled", "low"])
def test_deepseek_tool_roundtrip_preserves_reasoning(streaming, thinking):
    requests = []
    response_message = {
        "role": "assistant",
        "content": None,
        "reasoning_content": "lookup reasoning",
        "tool_calls": [
            {"id": "call_1", "type": "function", "function": {"name": "lookup", "arguments": "{}"}}
        ],
    }

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        first_request = len(requests) == 1
        message = response_message if first_request else {"role": "assistant", "content": "done"}
        finish_reason = "tool_calls" if first_request else "stop"
        envelope = {"id": "id", "created": 1, "model": "deepseek-test"}
        if payload.get("stream"):
            delta = dict(message)
            deltas = []
            if "tool_calls" in delta:
                delta["tool_calls"] = [{"index": 0, **delta["tool_calls"][0]}]
                delta["reasoning_content"] = "reasoning"
                deltas.append(({"role": "assistant", "reasoning_content": "lookup "}, None))
            deltas.append((delta, finish_reason))
            chunks = [
                {
                    **envelope,
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": part, "finish_reason": finish}],
                }
                for part, finish in deltas
            ]
            return httpx.Response(
                200,
                request=request,
                headers={"content-type": "text/event-stream"},
                text="".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
                + "data: [DONE]\n\n",
            )
        return httpx.Response(
            200,
            request=request,
            json={
                **envelope,
                "object": "chat.completion",
                "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
            },
        )

    model = _task_model(
        Settings(
            model="generic-reasoning-model",
            api_key="test",
            base_url="https://gateway.example.test/v1",
            thinking_mode=thinking,
        )
    )
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model.root_client = model.root_client.copy(http_client=client)
        model.client = model.root_client.chat.completions
        model.streaming = streaming
        runnable = model.bind_tools(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "lookup",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ]
        )
        prior_turn_ai = AIMessage(
            content="old answer", additional_kwargs={"reasoning_content": "stale reasoning"}
        )
        messages = [
            SystemMessage(content=[{"type": "text", "text": "rules"}, "\n\nmore rules"]),
            HumanMessage(content="earlier"),
            prior_turn_ai,
            HumanMessage(content="question"),
        ]
        reply = runnable.invoke(messages)
        assert reply.text == ""
        assert reply.tool_calls[0]["name"] == "lookup"
        messages.extend([reply, ToolMessage(content="result", tool_call_id="call_1")])
        assert runnable.invoke(messages).text == "done"
    if thinking == "low":
        assert all(req["reasoning_effort"] == "low" for req in requests)
    else:
        assert requests[0]["thinking"] == {"type": "enabled"}
    assert requests[0]["messages"][0] == {"role": "system", "content": "rules\n\nmore rules"}
    # Prior-turn reasoning_content must not be replayed across turns; current turn is replayed.
    assert "reasoning_content" not in requests[1]["messages"][2]
    assert requests[1]["messages"][4]["reasoning_content"] == "lookup reasoning"


def test_task_context_preinjects_template_structure_and_caches(tmp_path):
    from openpyxl import Workbook

    from folio.store import Store
    from folio.tools import DocumentTools
    from folio.tools.read import _cached_form_structure

    _cached_form_structure.cache_clear()
    store = Store(tmp_path)
    ws = store.create_workspace("Test")["id"]
    book = Workbook()
    sheet = book.active
    sheet.title = "报名表"
    sheet.append(["姓名", "学号"])
    sheet.append(["", ""])
    tpl_path = tmp_path / "form.xlsx"
    book.save(tpl_path)
    book.close()
    doc = store.add_document(ws, "报名表.xlsx", "template", tpl_path.read_bytes())
    tools = DocumentTools(store, ws, "t1")

    ctx = tools.task_context(doc["id"], None)
    assert "selected_form_structure" in ctx
    assert ctx["selected_form_structure"]["sheets"][0]["sheet"] == "报名表"
    assert "selected_form_preview" in ctx

    hits_before = _cached_form_structure.cache_info().hits
    tools.read(doc["id"], include_structure=True)
    assert _cached_form_structure.cache_info().hits == hits_before + 1


def test_loop_guard_blocks_third_consecutive_identical_call():
    from types import SimpleNamespace

    from langchain_core.messages import ToolMessage

    from folio.agent_policy import LoopGuardMiddleware

    guard = LoopGuardMiddleware(max_repeats=2)
    calls = 0

    def handler(req):
        nonlocal calls
        calls += 1
        return ToolMessage(content="ok", tool_call_id=req.tool_call["id"])

    req = SimpleNamespace(
        tool_call={"id": "c1", "name": "search_sources", "args": {"queries": ["x"]}}
    )
    assert guard.wrap_tool_call(req, handler).content == "ok"
    assert guard.wrap_tool_call(req, handler).content == "ok"
    blocked = guard.wrap_tool_call(req, handler)
    assert "已连续 3 次" in blocked.content
    assert calls == 2

    # Different call resets counter
    req2 = SimpleNamespace(
        tool_call={"id": "c2", "name": "search_sources", "args": {"queries": ["y"]}}
    )
    assert guard.wrap_tool_call(req2, handler).content == "ok"
    assert calls == 3


def test_utility_model_uses_low_reasoning_effort_and_retries():
    from folio.agent import utility_model

    model = utility_model(
        Settings(
            model="reasoning-model",
            api_key="test",
            base_url="https://gateway.example.test/v1",
            thinking_mode="low",
            max_retries=2,
        ),
        timeout=25,
        max_tokens=2048,
    )
    payload = model._get_request_payload([HumanMessage(content="classify")])
    assert payload.get("reasoning_effort") == "low"
    assert "thinking" not in (payload.get("extra_body") or {})
    assert model.max_retries == 1

    subagent = utility_model(
        Settings(
            model="reasoning-model",
            api_key="test",
            base_url="https://gateway.example.test/v1",
            thinking_mode="low",
            max_retries=2,
        ),
        timeout=60,
        max_tokens=4096,
        max_retries=2,
    )
    assert subagent.max_retries == 2


def test_task_context_preinjects_source_previews_and_respects_budget(tmp_path):
    from folio.store import Store
    from folio.tools import DocumentTools

    store = Store(tmp_path)
    ws = store.create_workspace("Test")["id"]
    small_a = store.add_document(ws, "a.txt", "source", "姓名：高焱\n学号：2306010123".encode())
    small_b = store.add_document(ws, "b.txt", "source", "成绩：94".encode())
    huge = store.add_document(
        ws, "huge.txt", "source", ("内容段落\n" * 80).encode("utf-8")
    )
    mem_doc = store.remember(ws, "偏好", "简练")

    tools = DocumentTools(store, ws, "t1")
    ctx = tools.task_context(None, None, supplementary_document_ids=[small_b["id"]])
    preview_ids = [item["id"] for item in ctx["source_previews"]]
    assert preview_ids == [small_b["id"], small_a["id"]]
    assert huge["id"] not in preview_ids
    assert mem_doc["document_id"] not in preview_ids
    assert ctx["source_previews"][1]["blocks"][0]["address"] == "line:0/offset:0"


def test_loop_guard_injects_recovery_hint_after_consecutive_errors():
    from types import SimpleNamespace

    from folio.agent_policy import LoopGuardMiddleware

    guard = LoopGuardMiddleware(max_repeats=5, max_consecutive_errors=3)

    def err_handler(req):
        return ToolMessage(
            content='{"error":"bad","error_info":{"code":"evidence_value_mismatch"}}',
            tool_call_id=req.tool_call["id"],
            name=req.tool_call["name"],
            status="error",
        )

    def ok_handler(req):
        return ToolMessage(
            content="ok",
            tool_call_id=req.tool_call["id"],
            name=req.tool_call["name"],
        )

    for idx in range(1, 4):
        req = SimpleNamespace(
            tool_call={"id": f"c{idx}", "name": "generate_table", "args": {"n": idx}}
        )
        res = guard.wrap_tool_call(req, err_handler)
        if idx < 3:
            assert "已连续失败" not in res.content
        else:
            assert "已连续失败 3 次" in res.content

    ok_req = SimpleNamespace(tool_call={"id": "c4", "name": "generate_table", "args": {"n": 4}})
    assert guard.wrap_tool_call(ok_req, ok_handler).content == "ok"
    after_reset = guard.wrap_tool_call(
        SimpleNamespace(tool_call={"id": "c5", "name": "generate_table", "args": {"n": 5}}),
        err_handler,
    )
    assert "已连续失败" not in after_reset.content
