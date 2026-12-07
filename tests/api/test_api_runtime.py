import io
import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from folio.api import create_app
from folio.config import Settings
from folio.services import classification, provider, tasks
from folio.store import Store


def test_runtime_settings_load_legacy_provider_and_persist_changes(tmp_path):
    provider_file = tmp_path / "provider.json"
    connection = {"model": "saved-model", "base_url": "https://example.com/v1", "api_key": "key"}
    provider_file.write_text(json.dumps(connection), encoding="utf-8")
    settings = Settings(data_dir=tmp_path, max_input_tokens=32_000, log_level="WARNING")
    changes = {
        "max_steps": 65,
        "model_timeout": 120,
        "max_input_tokens": 100_000,
        "max_output_tokens": 12_000,
        "max_retries": 0,
        "thinking_mode": "disabled",
        "log_level": "DEBUG",
    }
    endpoint = "/api/settings"
    with TestClient(create_app(settings)) as client:
        initial = client.get(endpoint).json()
        assert initial["model"] == connection["model"] and initial["configured"]
        assert initial["max_input_tokens"] == 32_000
        assert initial["log_level"] == "WARNING"
        assert initial["runtime_defaults"] == {
            "max_steps": 50,
            "model_timeout": 90,
            "max_input_tokens": 64_000,
            "max_output_tokens": 8192,
            "max_retries": 2,
            "thinking_mode": "default",
            "log_level": "INFO",
        }
        assert initial["runtime_limits"]["max_retries"] == {"min": 0, "max": 10}

        changed = client.put(endpoint, json={**connection, **changes})
        assert changed.status_code == 200
        assert all(changed.json()[field] == value for field, value in changes.items())

        # Old clients can still save only the connection details.
        assert client.put(endpoint, json=connection).status_code == 200
        assert json.loads(provider_file.read_text(encoding="utf-8")) == {**connection, **changes}

    with TestClient(create_app(settings)) as client:
        reloaded = client.get(endpoint).json()
        assert all(reloaded[field] == value for field, value in changes.items())
        private = {"api_key", "task_workers", "max_queued_tasks", "max_upload_bytes"}
        assert private.isdisjoint(reloaded)
        assert logging.getLogger("folio").getEffectiveLevel() == logging.DEBUG


def test_runtime_settings_validate_limits_and_enums(tmp_path):
    base = {"model": "model", "base_url": "https://example.com/v1"}
    invalid = {
        "max_steps": 0,
        "model_timeout": 601,
        "max_input_tokens": 1023,
        "max_output_tokens": 131_073,
        "max_retries": -1,
        "thinking_mode": "unsupported",
        "log_level": "VERBOSE",
    }
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        for field, value in [*invalid.items(), ("max_steps", True), ("model_timeout", 1.5)]:
            response = client.put("/api/settings", json={**base, field: value})
            assert response.status_code == 422, (field, value, response.text)
            assert response.json()["detail"][0]["loc"] == ["body", field]
        assert not (tmp_path / "provider.json").exists()


def test_log_level_changes_while_server_is_running(tmp_path):
    logger = logging.getLogger("folio.tests.runtime")
    settings = Settings(data_dir=tmp_path, log_level="WARNING")
    with TestClient(create_app(settings)) as client:
        logger.debug("before log level change")
        response = client.put(
            "/api/settings",
            json={"model": settings.model, "base_url": settings.base_url, "log_level": "DEBUG"},
        )
        assert response.status_code == 200
        assert logger.getEffectiveLevel() == logging.DEBUG
        logger.debug("after log level change")
    logs = (tmp_path / "logs" / "folio.log").read_text(encoding="utf-8")
    assert "before log level change" not in logs
    assert "after log level change" in logs


def test_deployment_limits_load_from_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    limits = {"task_workers": 1, "max_queued_tasks": 0, "max_upload_bytes": 5}
    for field in limits:
        monkeypatch.delenv(f"FOLIO_{field.upper()}", raising=False)
    env_file.write_text(
        "\n".join(f"FOLIO_{field.upper()}={value}" for field, value in limits.items()),
        encoding="utf-8",
    )
    settings = Settings(data_dir=tmp_path, _env_file=env_file)
    assert settings.model_dump(include=limits.keys()) == limits
    started, release = Event(), Event()

    def classify(store, workspace, job_id, doc_ids, settings, model):
        store.set_classification(workspace, job_id, "running")
        started.set()
        assert release.wait(5)
        store.set_classification(workspace, job_id, "completed")

    monkeypatch.setattr(classification, "run_classification", classify)
    with TestClient(create_app(settings)) as client:
        workspace = client.post("/api/workspaces", json={"name": "Work"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        assert client.post(base + "/classify").status_code == 202
        try:
            assert started.wait(5)
            other = client.post("/api/workspaces", json={"name": "Other"}).json()["id"]
            assert client.post(f"/api/workspaces/{other}/classify").status_code == 429
            large = client.post(base + "/documents", files={"file": ("large.txt", b"123456")})
            small = client.post(base + "/documents", files={"file": ("small.txt", b"12345")})
            assert large.status_code == 413
            assert small.status_code == 201
        finally:
            release.set()


def test_classification_recovers_and_reuses_same_workspace_batch(tmp_path, monkeypatch):
    calls = []
    release = Event()

    def classify(store, workspace, job_id, doc_ids, settings, model):
        calls.append(doc_ids)
        store.set_classification(workspace, job_id, "running")
        assert release.wait(10)
        store.set_classification(workspace, job_id, "completed")

    monkeypatch.setattr(classification, "run_classification", classify)
    app = create_app(Settings(data_dir=tmp_path, task_workers=1, max_queued_tasks=0))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        workspace = app.state.store.create_workspace("A")["id"]
        other = app.state.store.create_workspace("B")["id"]
        base = f"/api/workspaces/{workspace}/classify"
        other_base = f"/api/workspaces/{other}/classify"
        ids = [
            app.state.store.add_document(workspace, f"{i}.txt", "source", b"test")["id"]
            for i in range(2)
        ]
        try:
            requests = [
                pool.submit(client.post, base),
                pool.submit(client.post, base, json={"document_ids": [*reversed(ids), ids[0]]}),
            ]
            tickets = [future.result(timeout=5).json() for future in requests]
            job_id = tickets[0]["id"]
            assert tickets[1]["id"] == client.get(base).json()["id"] == job_id
            assert client.get(other_base).json() is None
            assert client.get(f"{other_base}/{job_id}").status_code == 404
            assert client.post(other_base, json={"document_ids": ids}).status_code == 404
            assert client.post(base, json={"document_ids": ids[:1]}).status_code == 429
        finally:
            release.set()
    assert calls == [sorted(ids)]
    assert app.state.store.active_classification(workspace) is None


def test_model_list_reuses_server_key_only_on_same_origin(tmp_path, monkeypatch):
    requests = []

    def open_models(request, timeout):
        requests.append(request.get_header("Authorization"))
        return io.BytesIO(b'{"data":[{"id":"model"}]}')

    monkeypatch.setattr(provider._model_list_opener, "open", open_models)
    settings = Settings(data_dir=tmp_path, base_url="https://localhost/v1", api_key="saved-key")
    with TestClient(create_app(settings)) as client:
        for base_url in (
            "https://LOCALHOST:443/other/",
            "https://localhost:8443/v1",
            "http://localhost/v1",
            "https://other.example/v1",
        ):
            response = client.post("/api/settings/models", json={"base_url": base_url})
            assert response.json() == {"models": ["model"]}
        assert requests == ["Bearer saved-key", None, None, None]

        changed = client.put(
            "/api/settings", json={"model": "model", "base_url": "https://other.example/v1"}
        )
        assert changed.status_code == 200
        assert changed.json()["configured"] is False
        client.post("/api/settings/models", json={"base_url": "https://other.example/v1"})
        assert requests[-1] is None
        assert settings.base_url == "https://localhost/v1"


def test_model_list_does_not_send_saved_key_through_cross_origin_redirect(tmp_path):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append((self.path, self.headers.get("Authorization")))
            if self.path.startswith("/redirect-"):
                host = "localhost" if self.path == "/redirect-cross/models" else "127.0.0.1"
                self.send_response(302)
                self.send_header("Location", f"http://{host}:{self.server.server_port}/models")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data":[{"id":"model"}]}')

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            settings = Settings(data_dir=tmp_path, base_url=base, api_key="saved-key")
            with TestClient(create_app(settings)) as client:
                cross = client.post(
                    "/api/settings/models", json={"base_url": base + "/redirect-cross"}
                )
                assert cross.status_code == 502
                same = client.post(
                    "/api/settings/models", json={"base_url": base + "/redirect-same"}
                )
                assert same.json() == {"models": ["model"]}
        finally:
            server.shutdown()
            thread.join()

    assert received == [
        ("/redirect-cross/models", "Bearer saved-key"),
        ("/redirect-same/models", "Bearer saved-key"),
        ("/models", "Bearer saved-key"),
    ]


def test_queued_classification_keeps_its_settings_snapshot(tmp_path, monkeypatch):
    captured = []

    def classify(store, workspace, job_id, doc_ids, settings, model):
        captured.append(settings)
        store.set_classification(workspace, job_id, "completed")

    monkeypatch.setattr(classification, "run_classification", classify)
    settings = Settings(
        data_dir=tmp_path,
        model="first",
        base_url="https://first.example",
        api_key="first-key",
        max_output_tokens=4096,
        thinking_mode="disabled",
    )
    app = create_app(settings)
    release = Event()
    with TestClient(app) as client:
        workers = app.state.runtime._executor
        blocked = [workers.submit(release.wait) for _ in range(2)]
        try:
            workspace = client.post("/api/workspaces", json={"name": "Work"}).json()["id"]
            base = f"/api/workspaces/{workspace}/classify"
            queued = client.post(base, json={})
            assert queued.status_code == 202
            assert client.get(f"{base}/{queued.json()['id']}").json()["status"] == "queued"
            changed = client.put(
                "/api/settings",
                json={
                    "model": "second",
                    "base_url": "https://second.example",
                    "api_key": "new-key",
                    "max_output_tokens": 8192,
                    "thinking_mode": "enabled",
                },
            )
            assert changed.status_code == 200
        finally:
            release.set()
            for worker in blocked:
                worker.result(timeout=5)
    assert len(captured) == 1
    snapshot = captured[0]
    assert (snapshot.model, snapshot.base_url, snapshot.api_key) == (
        "first", "https://first.example", "first-key"
    )
    assert snapshot.max_output_tokens == 4096 and snapshot.thinking_mode == "disabled"
    with pytest.raises(ValidationError, match="frozen_instance"):
        snapshot.max_output_tokens = 8192


def test_running_task_blocks_config_changes(tmp_path, monkeypatch):
    started, release = Event(), Event()

    def run_task(store, workspace, task_id, queued_at, settings, model, cancellation):
        store.set_task(workspace, task_id, "running")
        started.set()
        assert release.wait(5)
        store.finish_task(workspace, task_id, "completed")

    monkeypatch.setattr(tasks, "run_task", run_task)
    app = create_app(Settings(data_dir=tmp_path, api_key="saved-key"))
    with TestClient(app) as client:
        workspace = client.post("/api/workspaces", json={"name": "Work"}).json()["id"]
        try:
            submitted = client.post(
                f"/api/workspaces/{workspace}/tasks", json={"instruction": "List work"}
            )
            assert submitted.status_code == 202
            assert started.wait(5)
            changed = client.put(
                "/api/settings",
                json={"model": "new-model", "base_url": "https://provider.example"},
            )
            assert changed.status_code == 409
            assert not (tmp_path / "provider.json").exists()
        finally:
            release.set()


def test_only_missing_resources_become_404(tmp_path, monkeypatch):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app, raise_server_exceptions=False) as client:
        workspace = client.post("/api/workspaces", json={"name": "Work"}).json()["id"]
        base = f"/api/workspaces/{workspace}"
        missing = client.get(base + "/documents/missing")
        assert missing.status_code == 404
        assert missing.json()["detail"] == "未找到该文档"

        def broken_documents(workspace):
            raise KeyError("unexpected")

        monkeypatch.setattr(app.state.store, "documents", broken_documents)
        assert client.get(base + "/documents").status_code == 500


def test_indexes_are_added_after_legacy_schema_migration(tmp_path):
    with closing(sqlite3.connect(tmp_path / "folio.sqlite")) as conn:
        conn.executescript("""
            CREATE TABLE tasks (
                id TEXT PRIMARY KEY, workspace TEXT NOT NULL, request TEXT NOT NULL,
                template_id TEXT, status TEXT NOT NULL DEFAULT 'queued',
                result TEXT, error TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO tasks (id,workspace,request,status)
            VALUES ('old-task','old-workspace','saved request','completed');
            CREATE TABLE classifications (
                id TEXT PRIMARY KEY, workspace TEXT NOT NULL, status TEXT NOT NULL,
                items TEXT NOT NULL DEFAULT '[]', error TEXT, created_at TEXT
            );
            INSERT INTO classifications (id,workspace,status)
            VALUES ('old-job','old-workspace','completed');
        """)

    for _ in range(2):
        store = Store(tmp_path)
        task = store.task("old-workspace", "old-task")
        assert task["request"] == "saved request"
        assert task["conversation_id"] is None and task["duration_ms"] is None
        with store.connect() as conn:
            assert conn.execute(
                "SELECT document_ids FROM classifications WHERE id='old-job'"
            ).fetchone()[0] == "[]"
            plan = conn.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM tasks WHERE workspace=? AND conversation_id=? "
                "ORDER BY rowid",
                ("old-workspace", "conversation"),
            ).fetchall()
            assert any("tasks_by_conversation" in row["detail"] for row in plan)
