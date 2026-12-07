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
from langgraph.checkpoint.sqlite import SqliteSaver
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.services import task_completion
from folio.store import Store


def _wait_released(runtime, workspace, task):
    deadline = time.monotonic() + 5
    while (workspace, task) in runtime._task_jobs and time.monotonic() < deadline:
        time.sleep(0.02)
    assert (workspace, task) not in runtime._task_jobs


def test_seven_second_startup_lock_retries_before_calling_model(tmp_path):
    model = ScriptedModel(model="local", api_key="dummy", responses=[AIMessage(content="Done")])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Startup")["id"]
        base = f"/api/workspaces/{ws}"
        with closing(sqlite3.connect(tmp_path / "checkpoints.sqlite")) as connection:
            SqliteSaver(connection).setup()
            connection.execute("BEGIN IMMEDIATE")
            task = client.post(base + "/tasks", json={"instruction": "Run after release"}).json()[
                "id"
            ]
            time.sleep(1.5)
            assert model.calls == 0
            assert store.task(ws, task)["status"] == "queued"
            connection.rollback()
        assert wait_task(client, base, task)["status"] == "completed"
        assert model.calls == 1


def test_permanent_completion_error_releases_slot_and_recovery_never_reruns_model(
    tmp_path, monkeypatch
):
    model = ScriptedModel(
        model="local",
        api_key="dummy",
        responses=[
            call(
                "save_extraction",
                {
                    "fields": [
                        {
                            "address": "Count",
                            "value": 7,
                            "sources": [
                                {"document_id": "task_input", "address": "request", "quote": "7"}
                            ],
                        }
                    ]
                },
                1,
            ),
            AIMessage(content="Saved"),
            AIMessage(content="Other"),
        ],
    )
    app = create_app(
        Settings(data_dir=tmp_path, api_key="", task_workers=1, max_queued_tasks=0), model
    )
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Failure")["id"]
        other = store.create_workspace("Other")["id"]
        conversation = store.create_conversation(ws, "Recover")["id"]
        base = f"/api/workspaces/{ws}"
        original = store.finish_task
        attempts = []

        def invalid(workspace, *args, **kwargs):
            if workspace == ws:
                attempts.append(1)
                raise ValueError("private permanent fault")
            return original(workspace, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(store, "finish_task", invalid)
            task = client.post(
                base + "/tasks",
                json={
                    "instruction": "Record 7",
                    "conversation_id": conversation,
                },
            ).json()["id"]
            failed = wait_task(client, base, task)
            assert failed["status"] == "recovery_failed"
            assert "private" not in failed["error"]
            _wait_released(app.state.runtime, ws, task)
            time.sleep(0.4)
            assert len(attempts) == 1
            assert store.pending_task_completion(ws, task)["status"] == "completed"
            assert store.extractions(ws) == []
            started = time.monotonic()
            assert client.post(f"{base}/tasks/{task}/cancel").status_code == 200
            assert time.monotonic() - started < 2
            assert (
                client.post(
                    base + "/tasks",
                    json={
                        "instruction": "New",
                        "conversation_id": conversation,
                    },
                ).status_code
                == 409
            )
            alternate = client.post(
                f"/api/workspaces/{other}/tasks",
                json={
                    "instruction": "Other",
                },
            )
            assert alternate.status_code == 202
            assert (
                wait_task(client, f"/api/workspaces/{other}", alternate.json()["id"])["status"]
                == "completed"
            )
            assert client.post(f"/api/workspaces/{other}/tasks/{task}/recover").status_code == 404
            _wait_released(app.state.runtime, other, alternate.json()["id"])
        assert client.post(f"{base}/tasks/{task}/recover").status_code == 202
        assert wait_task(client, base, task)["status"] == "completed"
        assert model.calls == 3
        assert [record["field_value"] for record in store.extractions(ws)] == ["7"]


def test_cancelling_commit_is_rejected_promptly_instead_of_accepted_and_ignored(
    tmp_path, monkeypatch
):
    entered, release = threading.Event(), threading.Event()
    original = task_completion.complete_task

    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return original(*args, **kwargs)

    from folio.services import tasks

    monkeypatch.setattr(tasks, "complete_task", blocked)
    model = ScriptedModel(model="local", api_key="dummy", responses=[AIMessage(content="Done")])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        ws = app.state.store.create_workspace("Commit")["id"]
        base = f"/api/workspaces/{ws}"
        task = client.post(base + "/tasks", json={"instruction": "Finish"}).json()["id"]
        try:
            assert entered.wait(10)
            started = time.monotonic()
            response = client.post(f"{base}/tasks/{task}/cancel")
            assert response.status_code == 409
            assert time.monotonic() - started < 2
        finally:
            release.set()
        assert wait_task(client, base, task)["status"] == "completed"


def _crash_during_explicit_recovery(root, workspace, task):
    task_completion.resume_completion = lambda *args: os._exit(74)
    app = create_app(Settings(data_dir=Path(root), api_key=""))
    with TestClient(app) as client:
        client.post(f"/api/workspaces/{workspace}/tasks/{task}/recover")
        time.sleep(10)


def test_explicit_recovery_restart_preserves_matching_intent_and_snapshot(tmp_path, monkeypatch):
    model = ScriptedModel(model="local", api_key="dummy", responses=[AIMessage(content="Before")])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Restart")["id"]
        conversation = store.create_conversation(ws, "Restart")["id"]
        with monkeypatch.context() as patch:

            def invalid(*args, **kwargs):
                raise ValueError("permanent")

            patch.setattr(store, "finish_task", invalid)
            task = client.post(
                f"/api/workspaces/{ws}/tasks",
                json={
                    "instruction": "Before",
                    "conversation_id": conversation,
                },
            ).json()["id"]
            assert wait_task(client, f"/api/workspaces/{ws}", task)["status"] == "recovery_failed"
            _wait_released(app.state.runtime, ws, task)
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_during_explicit_recovery, args=(str(tmp_path), ws, task)
    )
    process.start()
    process.join(30)
    if process.is_alive():
        process.terminate()
        process.join(5)
        pytest.fail("Recovery crash fixture did not exit")
    assert process.exitcode == 74
    next_model = ScriptedModel(
        model="local", api_key="dummy", responses=[AIMessage(content="Next")]
    )
    restarted = create_app(Settings(data_dir=tmp_path, api_key=""), next_model)
    with TestClient(restarted) as client:
        store = restarted.state.store
        base = f"/api/workspaces/{ws}"
        assert store.task(ws, task)["status"] == "recovery_failed"
        assert store.pending_task_completion(ws, task)["result"]["message"] == "Before"
        assert client.post(f"{base}/tasks/{task}/recover").status_code == 202
        assert wait_task(client, base, task)["status"] == "completed"
        assert next_model.calls == 0
        next_task = client.post(
            base + "/tasks",
            json={
                "instruction": "Next",
                "conversation_id": conversation,
            },
        ).json()["id"]
        assert wait_task(client, base, next_task)["status"] == "completed"
        assert next_model.inputs == [["Before", "Next"]]


def test_recovery_attempt_column_upgrades_old_intents(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Legacy")["id"]
    task = store.create_task(ws, "Old", None)["id"]
    store.stage_task_completion(ws, task, "failed", None, "Old failure", 1)
    with store.connect() as conn:
        conn.execute("ALTER TABLE pending_task_completions DROP COLUMN recovery_attempted")
    migrated = Store(tmp_path)
    assert migrated.pending_task_completion(ws, task)["error"] == "Old failure"
    with migrated.connect() as conn:
        assert (
            conn.execute(
                "SELECT recovery_attempted FROM pending_task_completions "
                "WHERE workspace=? AND task=?",
                (ws, task),
            ).fetchone()[0]
            == 0
        )
