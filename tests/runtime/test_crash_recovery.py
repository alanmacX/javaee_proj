import multiprocessing
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.services import task_completion, tasks
from folio.services.runtime import TaskCancellation
from folio.store import Store


def _crash_at_boundary(root, phase):
    store = Store(Path(root))
    ws = store.create_workspace("Crash boundary")["id"]
    conversation = store.create_conversation(ws, "History")["id"]
    model = ScriptedModel(model="local", api_key="dummy", responses=[
        AIMessage(content="SPRUCE"),
        call("save_extraction", {"fields": [{
            "address": "Total", "value": 7,
            "sources": [{"document_id": "task_input", "address": "request", "quote": "7"}],
        }]}, 1),
        AIMessage(content="Saved"),
    ])
    settings = Settings(data_dir=Path(root), api_key="")
    first = store.create_task(ws, "The code is SPRUCE", None, conversation)["id"]
    tasks.run_task(store, ws, first, time.perf_counter(), settings, model, TaskCancellation())
    second = store.create_task(ws, "Record 7", None, conversation)["id"]
    if phase == "before_boundary":
        tasks.begin_turn = lambda *args, **kwargs: os._exit(73)
    elif phase == "after_boundary":
        tasks.build_agent = lambda *args, **kwargs: os._exit(73)
    else:
        stage = store.stage_task_completion

        def crash_after_intent(*args, **kwargs):
            stage(*args, **kwargs)
            os._exit(73)

        store.stage_task_completion = crash_after_intent
    tasks.run_task(store, ws, second, time.perf_counter(), settings, model, TaskCancellation())


@pytest.mark.parametrize("phase", ["before_boundary", "after_boundary", "after_intent"])
def test_crash_boundaries_preserve_completed_history_and_allow_next_turn(tmp_path, phase):
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_at_boundary, args=(str(tmp_path), phase)
    )
    process.start()
    process.join(45)
    if process.is_alive():
        process.terminate()
        process.join(5)
        pytest.fail("Crash fixture did not finish")
    assert process.exitcode == 73
    model = ScriptedModel(model="local", api_key="dummy", responses=[AIMessage(content="SPRUCE")])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.workspaces()[0]["id"]
        conversation = store.conversations(ws)[0]["id"]
        assert store.extractions(ws) == []
        history, _ = store.conversation_tasks(ws, conversation, 20, None)
        assert {task["status"] for task in history} == {"completed", "interrupted"}
        base = f"/api/workspaces/{ws}"
        response = client.post(base + "/tasks", json={
            "instruction": "What is the code?", "conversation_id": conversation,
        })
        assert response.status_code == 202
        assert wait_task(client, base, response.json()["id"])["status"] == "completed"
        assert model.inputs == [["The code is SPRUCE", "What is the code?"]]
        assert model.tool_results == [[]]
        with store.connect() as conn:
            assert conn.execute("SELECT count(*) FROM pending_task_completions").fetchone()[0] == 0


def test_checkpoint_write_lock_retries_completion_without_abandoning_task(tmp_path):
    acquired, release, failing = threading.Event(), threading.Event(), threading.Event()

    def hold_lock():
        assert failing.wait(25)
        with closing(sqlite3.connect(tmp_path / "checkpoints.sqlite", timeout=10)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            acquired.set()
            release.wait(30)
            connection.rollback()

    class FailingModel(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if self.calls == 1:
                self.calls += 1
                failing.set()
                assert acquired.wait(15)
                raise TimeoutError("private provider failure")
            return super()._generate(messages, stop, run_manager, **kwargs)

    model = FailingModel(model="local", api_key="dummy", responses=[
        AIMessage(content="Before"), AIMessage(content="Unused"), AIMessage(content="After"),
    ])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    lock_thread = threading.Thread(target=hold_lock)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Busy")["id"]
        conversation = store.create_conversation(ws, "Busy")["id"]
        base = f"/api/workspaces/{ws}"
        first = client.post(base + "/tasks", json={
            "instruction": "Before", "conversation_id": conversation,
        }).json()["id"]
        assert wait_task(client, base, first)["status"] == "completed"
        lock_thread.start()
        failed = client.post(base + "/tasks", json={
            "instruction": "Failure", "conversation_id": conversation,
        }).json()["id"]
        try:
            assert acquired.wait(20)
            # Wait until completion intent is persisted, then hold past 1s SQLite timeout.
            deadline = time.monotonic() + 8
            intent = None
            while time.monotonic() < deadline:
                intent = store.pending_task_completion(ws, failed)
                if intent is not None:
                    break
                time.sleep(0.05)
            time.sleep(1.2)
            assert store.task(ws, failed)["status"] == "running"
            assert (ws, failed) in app.state.runtime._task_jobs
            assert intent and intent["status"] == "failed"
            assert "private" not in str(intent)
        finally:
            release.set()
            lock_thread.join(10)
        assert wait_task(client, base, failed)["status"] == "failed"
        next_task = client.post(base + "/tasks", json={
            "instruction": "After", "conversation_id": conversation,
        })
        assert next_task.status_code == 202
        assert wait_task(client, base, next_task.json()["id"])["status"] == "completed"
        assert model.inputs[-1] == ["Before", "After"]


def test_permanent_completion_errors_require_explicit_recovery(tmp_path, monkeypatch):
    original = task_completion.resume_completion
    calls = 0

    def fail_repeatedly(*args):
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise RuntimeError("completion fault")
        return original(*args)

    monkeypatch.setattr(task_completion, "resume_completion", fail_repeatedly)
    model = ScriptedModel(model="local", api_key="dummy", responses=[AIMessage(content="Done")])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Recovery")["id"]
        base = f"/api/workspaces/{ws}"
        task = client.post(base + "/tasks", json={"instruction": "Run"}).json()["id"]
        assert wait_task(client, base, task)["status"] == "recovery_failed"
        for attempt in range(3):
            deadline = time.monotonic() + 8
            while (ws, task) in app.state.runtime._task_jobs and time.monotonic() < deadline:
                time.sleep(0.01)
            response = client.post(f"{base}/tasks/{task}/recover")
            assert response.status_code == 202
            expected = "completed" if attempt == 2 else "recovery_failed"
            assert wait_task(client, base, task)["status"] == expected
        assert calls >= 4
        assert store.pending_task_completion(ws, task) is None
