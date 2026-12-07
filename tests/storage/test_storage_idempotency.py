from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from folio.api import create_app
from folio.campus_seed import seed_campus_workspace
from folio.config import Settings
from folio.errors import NotFoundError
from folio.services import classification
from folio.store import Store


def test_upload_replay_is_atomic_and_scoped_to_workspace(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
        store = app.state.store
        workspace = store.create_workspace("Upload")["id"]
        other = store.create_workspace("Other")["id"]
        gate = Barrier(2)

        def upload():
            gate.wait(timeout=10)
            return client.post(
                f"/api/workspaces/{workspace}/documents",
                data={"operation_id": "logical-upload"}, files={"file": ("source.txt", b"sample")},
            )

        responses = list(executor.map(lambda _: upload(), range(2)))
        assert [r.status_code for r in responses] == [201, 201]
        document = responses[0].json()
        assert responses[1].json() == document
        assert len(store.documents(workspace)) == 1
        assert len(list((tmp_path / workspace / "documents").iterdir())) == 1
        retried = client.post(
            f"/api/workspaces/{workspace}/documents",
            data={"operation_id": "logical-upload"}, files={"file": ("source.txt", b"sample")},
        )
        assert retried.json()["id"] == document["id"]
        conflict = client.post(
            f"/api/workspaces/{workspace}/documents",
            data={"operation_id": "logical-upload"}, files={"file": ("source.txt", b"changed")},
        )
        assert conflict.status_code == 422
        foreign = client.post(
            f"/api/workspaces/{other}/documents",
            data={"operation_id": "logical-upload"}, files={"file": ("source.txt", b"sample")},
        )
        assert foreign.json()["id"] != document["id"]


def test_concurrent_seed_uses_stable_entry_ids_and_keeps_user_memories(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Samples")["id"]
    store.remember(workspace, "填表偏好", "User preference")
    barrier = Barrier(2)

    def seed(_):
        barrier.wait(timeout=10)
        return seed_campus_workspace(store, workspace)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(seed, range(2)))
    docs = store.documents(workspace, include_memory_documents=False)
    assert len(docs) == 6
    assert len({item["name"] for item in docs}) == 6
    assert sum(item["added_sources"] for item in results) == 4
    assert sum(item["added_templates"] for item in results) == 2
    assert sum(item["added_memories"] for item in results) == 1
    assert next(m for m in store.memories(workspace) if m["label"] == "填表偏好")["value"] == (
        "User preference"
    )
    assert seed_campus_workspace(Store(tmp_path), workspace)["added_sources"] == 0


def test_classification_empty_selection_is_rejected_before_enqueue(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(classification, "run_classification", lambda *args: calls.append(args))
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        workspace = app.state.store.create_workspace("Work")["id"]
        app.state.store.add_document(workspace, "sample.txt", "source", b"sample")
        response = client.post(
            f"/api/workspaces/{workspace}/classify", json={"document_ids": []}
        )
        assert response.status_code == 422
        assert calls == []
        assert app.state.store.active_classification(workspace) is None


def test_classification_fallback_and_job_publish_same_effective_labels(tmp_path, monkeypatch):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    document = store.add_document(workspace, "sample.txt", "source", b"sample")["id"]
    store.update_document_classification(workspace, document, "Old semantic", ["text"], "Old")
    job = store.create_classification(workspace, [document])["id"]

    def failed(*args):
        raise TimeoutError("private provider message")

    monkeypatch.setattr(classification, "_classify", failed)
    classification.run_classification(
        store, workspace, job, [document], Settings(data_dir=tmp_path), object()
    )
    [result] = store.classification(workspace, job)["items"]
    persisted = store.document(workspace, document)
    assert result["recognition_source"] == "结构识别"
    assert all(result[key] == persisted[key] for key in ("doc_type", "data_types", "summary"))
    foreign = store.create_workspace("Other")["id"]
    with pytest.raises(NotFoundError):
        store.create_classification(foreign, [document])
    other_job = store.create_classification(foreign, [])["id"]
    with pytest.raises(NotFoundError):
        store.complete_classification(foreign, other_job, [result])


@pytest.mark.parametrize("method,url", [("put", "/api/settings"), ("post", "/api/settings/models")])
@pytest.mark.parametrize("secret", ["private" * 400, {"nested": "private-key"}, ["private-key"]])
def test_invalid_settings_do_not_echo_sensitive_input(tmp_path, method, url, secret):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        response = getattr(client, method)(
            url, json={"model": "model", "base_url": "https://example.com/v1", "api_key": secret}
        )
    assert response.status_code == 422
    assert "private" not in response.text
    error = response.json()["detail"][0]
    assert error["loc"] == ["body", "api_key"]
    assert set(error) == {"type", "loc", "msg"}
    assert not (tmp_path / "provider.json").exists()


def test_continuation_base_and_running_tasks_are_workspace_scoped(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    foreign = store.create_workspace("Other")["id"]
    conversation = store.create_conversation(workspace, "Source")["id"]
    other = store.create_conversation(workspace, "Other")["id"]
    task = store.create_task(workspace, "Create", None, conversation)["id"]
    store.save_artifact(workspace, task, "base", Path("unused.txt"), {}, "base.txt")
    store.finish_task(workspace, task, "completed")
    with pytest.raises(NotFoundError):
        store.create_task(foreign, "Continue", None, base_artifact_id="base")
    with pytest.raises(ValueError, match="所属对话"):
        store.create_task(workspace, "Continue", None, other, base_artifact_id="base")
    continuation = store.create_task(
        workspace, "Continue", None, conversation, base_artifact_id="base", allow_memory=True
    )
    assert continuation["base_artifact_id"] == "base"
    assert continuation["allow_memory"] == 1
    assert store.active_tasks(workspace) == [continuation]
    assert store.active_tasks(foreign) == []
