import multiprocessing
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.services import titles
from folio.services.runtime import _data_directory_lock
from folio.store import Store


def _hold_directory(root, locked, release):
    with _data_directory_lock(root):
        locked.set()
        release.wait(60)


def test_store_initialization_waits_for_exclusive_startup(tmp_path):
    directory = tmp_path / "fresh"
    app = create_app(Settings(data_dir=directory))
    assert not directory.exists()
    with _data_directory_lock(directory):
        with pytest.raises(RuntimeError, match="数据目录已有"), TestClient(app):
            pass
        assert not (directory / "folio.sqlite").exists()
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert (directory / "folio.sqlite").is_file()


def test_second_server_cannot_interrupt_another_process(tmp_path):
    settings = Settings(data_dir=tmp_path)
    app = create_app(settings)
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    task = store.create_task(workspace, "Work", None)["id"]
    assert store.start_task(workspace, task)
    ctx = multiprocessing.get_context("spawn")
    locked, release = ctx.Event(), ctx.Event()
    owner = ctx.Process(target=_hold_directory, args=(tmp_path, locked, release))
    owner.start()
    try:
        assert locked.wait(30)
        with pytest.raises(RuntimeError, match="数据目录已有"), TestClient(app):
            pass
        assert store.task(workspace, task)["status"] == "running"
    finally:
        release.set()
        owner.join(30)
    assert owner.exitcode == 0
    with TestClient(app):
        assert store.task(workspace, task)["status"] == "interrupted"


def test_failed_extraction_retries_once_and_deletion_removes_only_its_outputs(tmp_path):
    secret = "sensitive upstream response body"

    class FailingModel(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if self.calls == 2:
                self.calls += 1
                raise TimeoutError(secret)
            return super()._generate(messages, stop, run_manager, **kwargs)

    args = {
        "fields": [
            {
                "address": "Entry",
                "value": 7,
                "sources": [{"document_id": "task_input", "address": "request", "quote": "7"}],
            }
        ]
    }
    model = FailingModel(
        model="local",
        api_key="dummy",
        responses=[
            AIMessage(content="Ready"),
            call("save_extraction", args, 1),
            AIMessage(content="Unused"),
            call("save_extraction", args, 2),
            AIMessage(content="Done"),
            AIMessage(content="Other"),
        ],
    )
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Work")["id"]
        foreign = store.create_workspace("Other")["id"]
        conversation = store.create_conversation(workspace, "Ledger")["id"]
        other = store.create_conversation(foreign, "Other")["id"]
        base = f"/api/workspaces/{workspace}"
        url = f"{base}/conversations/{conversation}"
        request = {"conversation_id": conversation, "instruction": "Record 7"}
        first = client.post(base + "/tasks", json={**request, "instruction": "Begin"}).json()
        assert wait_task(client, base, first["id"])["status"] == "completed"
        failed = client.post(base + "/tasks", json=request).json()["id"]
        assert wait_task(client, base, failed)["status"] == "failed"
        assert store.extractions(workspace) == []
        assert store.artifacts(workspace, failed) == []
        with closing(sqlite3.connect(tmp_path / "checkpoints.sqlite")) as conn:
            errors = conn.execute(
                "SELECT value FROM writes WHERE thread_id=? AND channel='__error__'",
                (conversation,),
            ).fetchall()
            # Failed turns now restore the complete pre-turn checkpoint and writes snapshot.
            assert errors == []
        retried = client.post(base + "/tasks", json=request).json()["id"]
        done = wait_task(client, base, retried)
        assert done["status"] == "completed"
        assert model.inputs[2] == ["Begin", "Record 7"]
        assert [r["field_value"] for r in store.extractions(workspace)] == ["7"]
        [file] = done["artifacts"]
        path = Path(store.artifact(workspace, file["id"])["path"])
        assert list(path.parent.iterdir()) == [path]
        extra_version = path.with_name("revision.json")
        extra_version.write_bytes(path.read_bytes())
        store.save_artifact(
            workspace,
            retried,
            "revision",
            extra_version,
            {"parent_artifact_id": file["id"]},
            "revision.json",
        )
        other_base = f"/api/workspaces/{foreign}"
        other_task = client.post(
            other_base + "/tasks",
            json={
                "instruction": "Other",
                "conversation_id": other,
            },
        ).json()["id"]
        assert wait_task(client, other_base, other_task)["status"] == "completed"
        assert client.delete(f"{other_base}/conversations/{conversation}").status_code == 404
        assert path.exists()
        assert client.delete(url).status_code == 200
        assert not path.exists() and not extra_version.exists()
        assert store.artifacts(workspace, retried) == []
        assert [r["field_value"] for r in store.extractions(workspace)] == ["7"]
        with closing(sqlite3.connect(tmp_path / "checkpoints.sqlite")) as conn:
            for table in ("checkpoints", "writes"):
                assert not conn.execute(
                    f"SELECT 1 FROM {table} WHERE thread_id=?", (conversation,)
                ).fetchone()
            assert conn.execute("SELECT 1 FROM checkpoints WHERE thread_id=?", (other,)).fetchone()
    log = (tmp_path / "logs" / "folio.log").read_text(encoding="utf-8")
    assert secret not in log and "error_type=TimeoutError" in log


def test_title_can_be_retried_after_provider_failure(tmp_path, monkeypatch):
    attempts = []

    def title(settings, request, model):
        attempts.append(request)
        if len(attempts) == 1:
            raise TimeoutError("private title failure")
        if len(attempts) == 2:
            return None
        return "Final"

    monkeypatch.setattr(titles, "draft_conversation_title", title)
    app = create_app(Settings(data_dir=tmp_path, api_key="dummy"))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Work")["id"]
        conversation = store.create_conversation(workspace, "新建对话")["id"]
        store.create_task(workspace, "Original", None, conversation)
        url = f"/api/workspaces/{workspace}/conversations/{conversation}/title"
        assert [client.post(url).json()["title"] for _ in range(4)] == [
            "Original",
            "Original",
            "Final",
            "Final",
        ]
    assert attempts == ["Original"] * 3
    log = (tmp_path / "logs" / "folio.log").read_text(encoding="utf-8")
    assert "private title failure" not in log and "error_type=TimeoutError" in log


def test_matching_title_survives_restart_and_legacy_conversation_upgrade(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path, api_key="dummy")
    old = Store(tmp_path)
    workspace = old.create_workspace("Work")["id"]
    conversation = old.create_conversation(workspace, "新建对话")["id"]
    old.create_task(workspace, "Legitimate title", None, conversation)
    with old.connect() as conn:
        conn.execute("ALTER TABLE conversations DROP COLUMN title_generated")
    attempts = []

    def title(settings, request, model):
        attempts.append(request)
        return request

    monkeypatch.setattr(titles, "draft_conversation_title", title)
    url = f"/api/workspaces/{workspace}/conversations/{conversation}/title"
    for _ in range(2):
        with TestClient(create_app(settings)) as client:
            assert client.post(url).json()["title"] == "Legitimate title"
    assert attempts == ["Legitimate title"]


def test_concurrent_memory_writers_share_id_and_only_current_source_is_visible(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    start = Barrier(8)

    def remember(number):
        start.wait(timeout=10)
        return store.remember(workspace, "Unit", f"Value {number}")

    with ThreadPoolExecutor(max_workers=8) as writers:
        results = list(writers.map(remember, range(8)))
    [current] = store.memories(workspace)
    assert {item["id"] for item in results} == {current["id"]}
    assert [doc["id"] for doc in store.documents(workspace)] == [current["document_id"]]
    assert [hit["document_id"] for hit in store.search_sources(workspace, ["value"], 10)] == [
        current["document_id"]
    ]


def test_old_ledger_upgrade_preserves_published_rows_and_discards_interrupted_work(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    queued = store.create_task(workspace, "Queued", None)["id"]
    with store.connect() as conn:
        conn.execute("DROP INDEX pending_extractions_by_task")
        conn.execute("ALTER TABLE extractions DROP COLUMN pending")
        conn.executemany(
            "INSERT INTO extractions (id,workspace,task_id,artifact_id,field_name,field_value,"
            "document_id,document_name,address,quote) VALUES (?,?,?,'a','f','1','d','d','p','q')",
            [("published", workspace, "old-deleted-task"), ("staged", workspace, queued)],
        )
    migrated = Store(tmp_path)
    assert [r["id"] for r in migrated.extractions(workspace)] == ["published"]
    migrated.interrupt_pending_jobs()
    with migrated.connect() as conn:
        assert conn.execute("SELECT count(*) FROM extractions").fetchone()[0] == 1


def test_deletion_resumes_after_locked_output_is_released(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path)
    app = create_app(settings)
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    conversation = store.create_conversation(workspace, "Delete")["id"]
    path = tmp_path / workspace / "outputs" / "draft.txt"
    path.parent.mkdir(parents=True)
    path.write_text("draft", encoding="utf-8")
    with TestClient(app) as client:
        task = store.create_task(workspace, "Draft", None, conversation)["id"]
        store.save_artifact(workspace, task, "file", path, {}, "draft.txt")
        store.finish_task(workspace, task, "completed")
        original_unlink = Path.unlink

        def locked(self, *args, **kwargs):
            if self == path:
                raise PermissionError("held open")
            return original_unlink(self, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "unlink", locked)
            assert client.delete(
                f"/api/workspaces/{workspace}/conversations/{conversation}"
            ).status_code == 200
        assert path.exists()
        assert client.get(f"/api/workspaces/{workspace}/artifacts/file").status_code == 404
    with TestClient(create_app(settings)):
        assert not path.exists()
