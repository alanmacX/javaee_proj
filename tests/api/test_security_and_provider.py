"""Phase 1 regression tests: Host/Origin security, provider limits, storage isolation & classify."""

import io
import json
import urllib.request

import pytest
from fastapi.testclient import TestClient

from folio.api import create_app
from folio.config import Settings
from folio.services import classification, provider
from folio.services.provider import ModelListError, ProviderSettings
from folio.store import Store


def test_host_and_origin_boundary_guard(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        assert client.get("/health", headers={"host": "127.0.0.1:8000"}).status_code == 200
        assert client.get("/health", headers={"host": "evil.attacker.com:8000"}).status_code == 403

        # Cross-origin / cross-site mutating requests are blocked.
        assert (
            client.post(
                "/api/workspaces",
                json={"name": "CSRF"},
                headers={"host": "127.0.0.1:8000", "origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/workspaces",
                json={"name": "CSRF"},
                headers={"host": "127.0.0.1:8000", "sec-fetch-site": "cross-site"},
            ).status_code
            == 403
        )
        # Same-origin mutating request succeeds.
        assert (
            client.post(
                "/api/workspaces",
                json={"name": "Allowed"},
                headers={
                    "host": "127.0.0.1:8000",
                    "origin": "http://127.0.0.1:8000",
                    "sec-fetch-site": "same-origin",
                },
            ).status_code
            == 201
        )

    # Custom allowed_hosts supports future open demo deployments.
    demo_app = create_app(
        Settings(data_dir=tmp_path, api_key="", allowed_hosts=("demo.folio.example",))
    )
    with TestClient(demo_app) as client:
        assert client.get("/health", headers={"host": "demo.folio.example"}).status_code == 200
        assert client.get("/health", headers={"host": "other.example"}).status_code == 403


def test_provider_rejects_port_zero_control_chars_and_oversized_response(tmp_path, monkeypatch):
    store = Store(tmp_path)
    ps = ProviderSettings(Settings(data_dir=tmp_path, api_key=""), store, injected_model=False)

    with pytest.raises(ValueError, match="接口地址"):
        ps.save("m", "http://127.0.0.1:0", "sk-ok")

    with pytest.raises(ValueError, match="控制字符"):
        ps.save("m", "https://api.deepseek.com", "sk-bad\r\nX-Injected: 1")

    class HugeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n=-1):
            return b"x" * (provider._MAX_MODEL_LIST_BYTES + 1 if n < 0 else n)

    monkeypatch.setattr(provider._model_list_opener, "open", lambda req, timeout=15: HugeResponse())
    with pytest.raises(ModelListError, match="过大"):
        ps.list_models("https://api.deepseek.com", "sk-ok")

    # Opener installs neither ProxyHandler nor File/FTP/Data handlers.
    assert not any(
        isinstance(
            h,
            (
                urllib.request.ProxyHandler,
                urllib.request.FileHandler,
                urllib.request.FTPHandler,
                urllib.request.DataHandler,
            ),
        )
        for h in provider._model_list_opener.handlers
    )


def test_storage_task_and_event_methods_enforce_workspace_isolation(tmp_path):
    store = Store(tmp_path)
    ws_a = store.create_workspace("A")["id"]
    ws_b = store.create_workspace("B")["id"]
    task_a = store.create_task(ws_a, "Hello", None)["id"]

    assert store.start_task(ws_b, task_a) is False
    assert store.start_task(ws_a, task_a) is True
    store.event(ws_b, task_a, "tool_start", {"bad": True})
    store.event(ws_a, task_a, "tool_start", {"ok": True})
    assert store.events(ws_b, task_a) == []
    events = store.events(ws_a, task_a)
    assert any(ev["payload"].get("ok") for ev in events)
    assert not any(ev["payload"].get("bad") for ev in events)


def test_classification_marks_failed_when_running_transition_errors(tmp_path, monkeypatch):
    store = Store(tmp_path)
    ws = store.create_workspace("Cls")["id"]
    doc = store.add_document(ws, "note.txt", "source", b"Hello")
    job = store.create_classification(ws, [doc["id"]])

    original = store.set_classification
    calls = 0

    def fail_running(workspace, job_id, status, **kwargs):
        nonlocal calls
        calls += 1
        if status == "running":
            raise RuntimeError("transient fault")
        return original(workspace, job_id, status, **kwargs)

    monkeypatch.setattr(store, "set_classification", fail_running)
    classification.run_classification(
        store, ws, job["id"], [doc["id"]], Settings(data_dir=tmp_path, api_key=""), None
    )
    assert store.classification(ws, job["id"])["status"] == "failed"
    assert io.BytesIO is not None


def test_run_classification_concurrent_preserves_order_and_retries_empty(tmp_path):
    from threading import Lock
    from types import SimpleNamespace

    store = Store(tmp_path)
    ws = store.create_workspace("WS")["id"]
    docs = [
        store.add_document(ws, f"doc{i}.txt", "source", f"内容 {i}".encode())
        for i in range(3)
    ]
    ids = [d["id"] for d in docs]
    job = store.create_classification(ws, ids)
    seen = {}
    lock = Lock()

    class RetryingFakeModel:
        def invoke(self, messages):
            content = messages[-1].content
            idx = next(i for i in range(3) if f"doc{i}.txt" in content)
            with lock:
                attempt = seen.get(idx, 0)
                seen[idx] = attempt + 1
            if idx == 0 and attempt == 0:
                return SimpleNamespace(text="")
            return SimpleNamespace(
                text=json.dumps(
                    {
                        "doc_type": f"类型{idx}",
                        "data_types": ["文本"],
                        "summary": f"摘要{idx}",
                    },
                    ensure_ascii=False,
                )
            )

    classification.run_classification(
        store, ws, job["id"], ids, Settings(data_dir=tmp_path, api_key=""), RetryingFakeModel()
    )
    done = store.classification(ws, job["id"])
    assert done["status"] == "completed"
    assert [item["document_id"] for item in done["items"]] == ids
    assert all(item["recognition_source"] == "语义识别" for item in done["items"])
    assert [item["doc_type"] for item in done["items"]] == ["类型0", "类型1", "类型2"]
