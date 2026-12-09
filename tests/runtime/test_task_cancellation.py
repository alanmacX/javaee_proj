import json
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from workflow_support import ScriptedModel, call, wait_task

from folio.agent_policy import CancellationGuard
from folio.api import create_app
from folio.config import Settings


def _workspace(client):
    workspace = client.post("/api/workspaces", json={"name": "Work"}).json()["id"]
    return f"/api/workspaces/{workspace}"


def _submit(client, base, instruction, conversation_id=None):
    response = client.post(
        f"{base}/tasks", json={"instruction": instruction, "conversation_id": conversation_id}
    )
    assert response.status_code == 202
    return response.json()["id"]


def _assert_cancelled_stream(response, statuses):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    messages = []
    for packet in response.text.strip().split("\n\n"):
        lines = packet.splitlines()
        event = next(line.removeprefix("event: ") for line in lines if line.startswith("event: "))
        data = next(line.removeprefix("data: ") for line in lines if line.startswith("data: "))
        messages.append((event, json.loads(data)))
    assert [
        row["payload"]["status"]
        for event, rows in messages
        if event == "events"
        for row in rows
        if row["kind"] == "status"
    ] == statuses
    assert messages[-2][0] == "task"
    assert messages[-2][1]["status"] == "cancelled"
    assert messages[-2][1]["result"] is None
    assert messages[-1] == ("done", {})


def test_cancel_queued_task_releases_its_slot_without_running(tmp_path):
    model = ScriptedModel(model="test", api_key="test", responses=[AIMessage(content="Done")])
    app = create_app(Settings(data_dir=tmp_path, task_workers=1, max_queued_tasks=0), model)
    release = Event()
    with TestClient(app) as client:
        worker = app.state.runtime._executor.submit(release.wait, 10)
        try:
            base = _workspace(client)
            task_id = _submit(client, base, "Cancel queued")
            task = f"{base}/tasks/{task_id}"
            assert client.get(task).json()["status"] == "queued"
            assert client.post(f"{base}/tasks", json={"instruction": "Extra"}).status_code == 429
            assert client.post(f"{_workspace(client)}/tasks/{task_id}/cancel").status_code == 404
            for _ in range(2):
                cancelled = client.post(f"{task}/cancel")
                assert cancelled.status_code == 200
                assert cancelled.json()["status"] == "cancelled"
            _assert_cancelled_stream(client.get(f"{task}/stream"), ["cancelled"])
            following = _submit(client, base, "Use released slot")
        finally:
            release.set()
            worker.result(timeout=5)
        assert wait_task(client, base, following)["status"] == "completed"
        assert model.inputs == [["Use released slot"]]


def test_cancel_running_delegation_and_continue_conversation(tmp_path, monkeypatch):
    model = ScriptedModel(
        model="test",
        api_key="test",
        responses=[
            AIMessage(content="First reply"),
            call("task", {"subagent_type": "evidence-reader", "description": "Find sources"}, 1),
            call("list_documents", {}, 2),
            AIMessage(content="Next reply"),
        ],
    )
    entered_tool, release_tool, stream_started = Event(), Event(), Event()
    original_wrap = CancellationGuard.wrap_tool_call

    def pause_before_tool(guard, request, handler):
        if request.tool_call["name"] == "list_documents":
            entered_tool.set()
            assert release_tool.wait(10)
        return original_wrap(guard, request, handler)

    monkeypatch.setattr(CancellationGuard, "wrap_tool_call", pause_before_tool)
    app = create_app(Settings(data_dir=tmp_path), model)
    with TestClient(app) as client:
        # An unfinished title job must not keep a cancelled task's SSE connection open.
        title_job = Future()

        def schedule_title(workspace, conversation_id, settings=None):
            if settings is None:
                stream_started.set()
            return title_job

        monkeypatch.setattr(app.state.runtime.titles, "schedule", schedule_title)
        base = _workspace(client)
        conversation = client.post(f"{base}/conversations", json={"name": "Work"}).json()["id"]
        first = _submit(client, base, "First turn", conversation)
        assert wait_task(client, base, first)["status"] == "completed"
        interrupted = _submit(client, base, "Interrupted turn", conversation)
        task = f"{base}/tasks/{interrupted}"
        with ThreadPoolExecutor(max_workers=1) as streams:
            try:
                assert entered_tool.wait(5)
                stream = streams.submit(client.get, f"{task}/stream")
                assert stream_started.wait(5)
                cancelled = client.post(f"{task}/cancel")
                assert cancelled.status_code == 200
                assert cancelled.json()["status"] == "running"
                release_tool.set()
                response = stream.result(timeout=5)
            finally:
                release_tool.set()
                title_job.set_result(None)
        _assert_cancelled_stream(response, ["running", "cancelled"])
        events = client.get(f"{task}/events").json()
        assert all(row["kind"] != "tool_start" for row in events)
        assert all(row["kind"] != "assistant_message" for row in events)
        assert client.post(f"{task}/cancel").json()["status"] == "cancelled"

        following = _submit(client, base, "Next turn", conversation)
        assert wait_task(client, base, following)["result"]["message"] == "Next reply"
        completed = f"{base}/tasks/{following}"
        assert client.post(f"{completed}/cancel").json()["status"] == "completed"
    assert model.inputs[2] == ["Find sources"]
    assert model.inputs[-1] == ["First turn", "Next turn"]
    assert model.calls == 4



def test_delete_conversation_cleans_task_operations_and_pending_completions(tmp_path):
    from folio.store import Store

    store = Store(tmp_path)
    ws = store.create_workspace("Cleanup")["id"]
    conv = store.create_conversation(ws, "Temp")["id"]
    task = store.create_task(ws, "Run", None, conv, operation_id="op-del-1")["id"]
    store.stage_task_completion(ws, task, "completed", {"message": "ok"}, None, 10)
    store.finish_task(ws, task, "completed", result={"message": "ok"})
    store.delete_conversation(ws, conv)
    with store.connect() as conn:
        assert conn.execute("SELECT count(*) FROM task_operations").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM pending_task_completions").fetchone()[0] == 0
