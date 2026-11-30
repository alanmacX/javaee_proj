import io
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

from fastapi.testclient import TestClient

from folio.api import create_app
from folio.config import Settings
from folio.services import classification, provider, tasks
from folio.store import Store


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
        captured.append((settings.model, settings.base_url, settings.api_key))
        store.set_classification(job_id, "completed")

    monkeypatch.setattr(classification, "run_classification", classify)
    settings = Settings(
        data_dir=tmp_path, model="first", base_url="https://first.example", api_key="first-key"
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
                },
            )
            assert changed.status_code == 200
        finally:
            release.set()
            for worker in blocked:
                worker.result(timeout=5)
    assert captured == [("first", "https://first.example", "first-key")]


def test_running_task_blocks_config_changes(tmp_path, monkeypatch):
    started, release = Event(), Event()

    def run_task(store, workspace, task_id, queued_at, settings, model):
        store.set_task(task_id, "running")
        started.set()
        assert release.wait(5)
        store.finish_task(task_id, "completed")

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
        """)

    for _ in range(2):
        store = Store(tmp_path)
        task = store.task("old-workspace", "old-task")
        assert task["request"] == "saved request"
        assert task["conversation_id"] is None and task["duration_ms"] is None
        with store.connect() as conn:
            plan = conn.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM tasks WHERE workspace=? AND conversation_id=? "
                "ORDER BY rowid",
                ("old-workspace", "conversation"),
            ).fetchall()
            assert any("tasks_by_conversation" in row["detail"] for row in plan)
