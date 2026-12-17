import time

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings


def _setup(client):
    workspace = client.post("/api/workspaces", json={"name": "交互测试"}).json()["id"]
    return f"/api/workspaces/{workspace}"


def _upload(client, base, name):
    return client.post(
        f"{base}/documents", files={"file": (name, b"before")},
    ).json()["id"]


def _edit(document, number):
    return call("edit_document", {"document_id": document, "old": "before", "new": "after"}, number)


def _pending(client, url):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        task = client.get(url).json()
        if pending := task.get("file_confirmation"):
            assert not task["artifacts"]
            return pending
        assert task["status"] not in {"failed", "completed"}, task
        time.sleep(0.025)
    raise AssertionError("没有收到文件确认")


def _decide(client, url, kind, pending, approved):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        res = client.post(f"{url}/{kind}-confirmation", json={
            "id": pending["id"], "approved": approved,
        })
        if res.status_code != 409:
            return res
        time.sleep(0.025)
    raise AssertionError(res.text)


def test_agent_batches_file_approval_and_reuses_it_only_in_same_conversation(tmp_path, monkeypatch):
    from folio.services import tasks

    observed = []
    original = tasks._execute_task

    def observe(store, task, settings, *args, **kwargs):
        observed.append((task["id"], settings.thinking_mode))
        return original(store, task, settings, *args, **kwargs)

    monkeypatch.setattr(tasks, "_execute_task", observe)
    model = ScriptedModel(model="test", api_key="test")
    app = create_app(Settings(data_dir=tmp_path, task_workers=1), model=model)
    with TestClient(app) as client:
        base = _setup(client)
        first, second, third = [_upload(client, base, f"{i}.txt") for i in (1, 2, 3)]
        conversation = client.post(f"{base}/conversations", json={"name": "修改"}).json()["id"]
        model.responses = [
            AIMessage(
                content="", tool_calls=[*_edit(first, 1).tool_calls, *_edit(second, 2).tool_calls],
            ),
            AIMessage(content="两份文件已生成新版本"),
            _edit(first, 3), AIMessage(content="再次修改完成"),
            _edit(third, 4), AIMessage(content="未修改未获授权的文件"),
            _edit(first, 5), AIMessage(content="完成"),
        ]

        def submit(session=conversation):
            return client.post(f"{base}/tasks", json={
                "instruction": "修改文件", "conversation_id": session, "thinking_mode": "high",
            }).json()["id"]

        task = submit()
        url = f"{base}/tasks/{task}"
        pending = _pending(client, url)
        assert {item["name"] for item in pending["files"]} == {"1.txt", "2.txt"}
        assert model.calls == 1
        # Simulate time already spent before the user approved, without a ten-second sleep.
        with app.state.store.connect() as conn:
            conn.execute(
                "UPDATE tasks SET created_at=datetime('now','-10 seconds') WHERE id=?", (task,),
            )
        stream = client.get(f"{url}/stream").text
        assert "event: task" in stream and '"file_confirmation"' in stream
        assert stream.rstrip().endswith("data: {}")
        other = _setup(client)
        assert client.post(f"{other}/tasks/{task}/file-confirmation", json={
            "id": pending["id"], "approved": True,
        }).status_code == 404
        assert _decide(client, url, "file", pending, True).status_code == 202
        result = wait_task(client, base, task, approve_files=False)
        assert result["status"] == "completed", result
        assert len(result["artifacts"]) == 2
        assert result["duration_ms"] >= 10_000
        assert result["result"]["duration_ms"] == result["duration_ms"]
        assert app.state.store.task(base.rsplit("/", 1)[-1], task)["duration_ms"] >= 10_000
        # Existing history written by the old segmented timer still displays wall time.
        with app.state.store.connect() as conn:
            conn.execute("UPDATE tasks SET duration_ms=100 WHERE id=?", (task,))
        past = client.get(f"{base}/conversations/{conversation}").json()["tasks"][0]
        assert past["duration_ms"] >= 10_000
        assert past["result"]["duration_ms"] == past["duration_ms"]
        assert all(file["versions"][0]["kind"] == "document_edit" for file in result["artifacts"])
        assert model.calls == 2
        assert observed[:2] == [(task, "high"), (task, "high")]
        assert client.get("/api/settings").json()["thinking_mode"] == "low"
        assert client.get(f"{base}/documents/{first}").json()["blocks"][0]["text"] == "before"

        result = wait_task(client, base, submit(), approve_files=False)
        assert len(result["artifacts"]) == 1
        new_task = submit()
        new_url = f"{base}/tasks/{new_task}"
        pending = _pending(client, new_url)
        assert [item["id"] for item in pending["files"]] == [third]
        assert _decide(client, new_url, "file", pending, False).status_code == 202
        result = wait_task(client, base, new_task, approve_files=False)
        assert result["status"] == "completed" and not result["artifacts"]
        assert any(name == "edit_document" and status == "error"
                   for name, status, _ in model.tool_results[-1])

        unrelated = submit(None)
        unrelated_url = f"{base}/tasks/{unrelated}"
        assert [item["id"] for item in _pending(client, unrelated_url)["files"]] == [first]
        assert client.post(f"{unrelated_url}/cancel").status_code == 200
        assert wait_task(client, base, unrelated, approve_files=False)["status"] == "cancelled"


def test_memory_suggestion_finishes_without_writing_until_user_chooses(tmp_path):
    model = ScriptedModel(model="test", api_key="test")
    model.responses = [
        AIMessage(content="", tool_calls=[
            *call("remember_user_fact", {"label": "专业", "value": "软件工程"}, 1).tool_calls,
            *call("remember_user_fact", {"label": "格式偏好", "value": "摘要在前"}, 2).tool_calls,
        ]),
        AIMessage(content="收到"),
    ]
    with TestClient(create_app(Settings(data_dir=tmp_path), model=model)) as client:
        base = _setup(client)
        ident = client.post(f"{base}/tasks", json={
            "instruction": "我的专业是软件工程；以后格式上请将摘要放在最前。",
        }).json()["id"]
        task = wait_task(client, base, ident, approve_files=False)
        assert task["status"] == "completed"
        assert client.get(f"{base}/memories").json() == []
        suggestions = {item["label"]: item for item in task["memory_suggestions"]}
        url = f"{base}/tasks/{ident}"
        assert _decide(client, url, "memory", suggestions["格式偏好"], False).status_code == 200
        assert _decide(client, url, "memory", suggestions["专业"], True).status_code == 200
        assert client.get(url).json()["memory_suggestions"] == []
        assert [(m["label"], m["value"]) for m in client.get(f"{base}/memories").json()] == [
            ("专业", "软件工程"),
        ]
