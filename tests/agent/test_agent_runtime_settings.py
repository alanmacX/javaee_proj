import json

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from folio.agent import _task_model
from folio.config import Settings


@pytest.mark.parametrize(
    ("url", "thinking", "wire_thinking"),
    [
        ("https://api.openai.com/v1", "default", None),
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
    token_keys = {"max_tokens", "max_completion_tokens"} & payload.keys()
    assert len(token_keys) == 1 and payload[next(iter(token_keys))] == 4096


@pytest.mark.parametrize("streaming", [False, True])
def test_deepseek_tool_roundtrip_preserves_reasoning(streaming):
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
            thinking_mode="enabled",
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
    assert requests[0]["thinking"] == {"type": "enabled"}
    assert requests[0]["messages"][0] == {"role": "system", "content": "rules\n\nmore rules"}
    # Prior-turn reasoning_content must not be replayed across turns; current turn is replayed.
    assert "reasoning_content" not in requests[1]["messages"][2]
    assert requests[1]["messages"][4]["reasoning_content"] == "lookup reasoning"
