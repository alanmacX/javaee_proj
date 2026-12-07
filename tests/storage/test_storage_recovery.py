import multiprocessing
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from workflow_support import ScriptedModel, call, template, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.store import Store


def _extract(number):
    return call("save_extraction", {"fields": [{
        "address": "Count", "value": 7,
        "sources": [{"document_id": "task_input", "address": "request", "quote": "7"}],
    }]}, number)


def test_task_receipt_replay_does_not_run_or_publish_twice(tmp_path):
    model = ScriptedModel(model="offline", api_key="dummy", responses=[
        _extract(1), AIMessage(content="Saved"), _extract(2), AIMessage(content="Saved again"),
    ])
    app = create_app(Settings(data_dir=tmp_path), model)
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Receipts")["id"]
        conversation = store.create_conversation(workspace, "Receipts")["id"]
        base = f"/api/workspaces/{workspace}"
        payload = {"instruction": "Record 7", "conversation_id": conversation,
                   "operation_id": "first-logical-send"}
        accepted = client.post(base + "/tasks", json=payload)
        assert accepted.status_code == 202
        first = accepted.json()["id"]
        assert wait_task(client, base, first)["status"] == "completed"
        # The browser lost the accepted response, then retries after the task has completed.
        repeated = client.post(base + "/tasks", json=payload)
        assert repeated.status_code == 202 and repeated.json()["id"] == first
        assert model.calls == 2
        assert len(store.extractions(workspace)) == 1
        conflicting = client.post(base + "/tasks", json={**payload, "instruction": "Record 8"})
        assert conflicting.status_code == 422
        explicit = client.post(base + "/tasks", json={**payload, "operation_id": "send-again"})
        assert explicit.status_code == 202 and explicit.json()["id"] != first
        assert wait_task(client, base, explicit.json()["id"])["status"] == "completed"
        assert model.calls == 4 and len(store.extractions(workspace)) == 2
    # The receipt survives a restart and can be retrieved without a configured model.
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key=""))) as client:
        replayed = client.post(base + "/tasks", json=payload)
        assert replayed.status_code == 202 and replayed.json()["id"] == first
        assert replayed.json()["status"] == "completed"


def test_concurrent_task_replay_is_scoped_and_does_not_need_a_free_queue_slot(tmp_path):
    model = ScriptedModel(model="offline", api_key="dummy", responses=[
        AIMessage(content="Done"), AIMessage(content="Other workspace"),
    ])
    app = create_app(Settings(data_dir=tmp_path, task_workers=1, max_queued_tasks=0), model)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        workspace = app.state.store.create_workspace("First")["id"]
        other = app.state.store.create_workspace("Second")["id"]
        gate = Barrier(2)

        def submit(_):
            gate.wait(timeout=10)
            return client.post(f"/api/workspaces/{workspace}/tasks", json={
                "instruction": "Run", "operation_id": "shared-id",
            })

        responses = list(pool.map(submit, range(2)))
        assert [response.status_code for response in responses] == [202, 202]
        assert responses[0].json()["id"] == responses[1].json()["id"]
        assert wait_task(client, f"/api/workspaces/{workspace}",
                         responses[0].json()["id"])["status"] == "completed"
        foreign = client.post(f"/api/workspaces/{other}/tasks", json={
            "instruction": "Run", "operation_id": "shared-id",
        })
        assert foreign.status_code == 202
        assert foreign.json()["id"] != responses[0].json()["id"]
        assert wait_task(client, f"/api/workspaces/{other}", foreign.json()["id"])["status"] == (
            "completed"
        )
        assert model.calls == 2


def test_supplementary_ids_disambiguate_same_names_and_validate_ownership(tmp_path):
    model = ScriptedModel(model="offline", api_key="dummy", responses=[AIMessage(content="Done")])
    app = create_app(Settings(data_dir=tmp_path), model)
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Supplements")["id"]
        other = store.create_workspace("Other")["id"]
        selected, unselected = [store.add_document(workspace, "Supplement.md", "source", body)["id"]
                                for body in (b"East", b"West")]
        foreign = store.add_document(other, "Supplement.md", "source", b"Private")["id"]
        archived = store.add_document(workspace, "Old.md", "source", b"Old")["id"]
        store.archive_document(workspace, archived)
        memory = store.remember(workspace, "Unit", "A")["document_id"]
        base = f"/api/workspaces/{workspace}"
        for unavailable in (foreign, archived, memory, "missing"):
            response = client.post(base + "/tasks", json={
                "instruction": "Continue", "operation_id": "not-created",
                "supplementary_document_ids": [unavailable],
            })
            assert response.status_code == 404
        payload = {"instruction": "Continue", "operation_id": "supplement-send",
                   "supplementary_document_ids": [selected]}
        task = client.post(base + "/tasks", json=payload).json()["id"]
        assert wait_task(client, base, task)["status"] == "completed"
        assert store.task(workspace, task)["supplementary_document_ids"] == [selected]
        conflict = client.post(base + "/tasks", json={
            **payload, "supplementary_document_ids": [unselected],
        })
        assert conflict.status_code == 422
        assert model.calls == 1
        assert "supplementary_document_ids" in str(model.system_inputs)


@pytest.mark.parametrize("threaded", [False, True])
def test_partial_outputs_are_marked_searchable_and_can_continue(tmp_path, threaded):
    class FailingModel(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if self.calls == 1:
                self.calls += 1
                raise TimeoutError("private provider failure")
            return super()._generate(messages, stop, run_manager, **kwargs)

    model = FailingModel(model="offline", api_key="dummy", responses=[])
    app = create_app(Settings(data_dir=tmp_path), model)
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Partial")["id"]
        source = store.add_document(workspace, "Draft.txt", "source", b"Alice")["id"]
        conversation = store.create_conversation(workspace, "Partial")["id"] if threaded else None
        model.responses = [
            call("edit_document", {"document_id": source, "old": "Alice", "new": "Beth"}, 1),
            AIMessage(content="Unused"),
            call("edit_document", {"document_id": source, "old": "Beth", "new": "Cara"}, 2),
            AIMessage(content="Done"),
        ]
        base = f"/api/workspaces/{workspace}"
        task = client.post(base + "/tasks", json={
            "instruction": "Edit name", "conversation_id": conversation,
        }).json()["id"]
        failed = wait_task(client, base, task)
        assert failed["status"] == "failed"
        [artifact] = failed["artifacts"]
        assert artifact["report"]["partial"] is True
        preview = client.get(base + f"/artifacts/{artifact['id']}").json()
        assert preview["report"]["partial"] is True
        assert client.get(artifact["download_url"]).text == "Beth"
        hits = client.get(base + "/search", params={"q": "Draft"}).json()["artifacts"]
        assert hits[0]["partial"] is True
        resolved = client.post(base + f"/artifacts/{artifact['id']}/conversation")
        assert resolved.status_code == 200
        continuation = client.post(base + "/tasks", json={
            "instruction": "Continue editing", "conversation_id": resolved.json()["id"],
            "base_artifact_id": artifact["id"],
        })
        assert continuation.status_code == 202
        completed = wait_task(client, base, continuation.json()["id"])
        assert completed["status"] == "completed"
        [final] = completed["artifacts"]
        assert not final["report"].get("partial")
        assert client.get(final["download_url"]).text == "Cara"


def _crash_upload(root, workspace, legacy):
    import folio.documents

    store = Store(Path(root))

    def terminate(_):
        if legacy:
            with store.connect() as conn:
                conn.execute("DELETE FROM pending_document_imports")
        os._exit(73)

    folio.documents.parse = terminate
    store.add_document(workspace, "attempt.txt", "source", b"upload content",
                       operation_id="stable-upload")


def test_unrecovered_outputs_stay_hidden_and_block_their_conversation(tmp_path):
    model = ScriptedModel(model="offline", api_key="dummy", responses=[])
    app = create_app(Settings(data_dir=tmp_path), model)
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Recovery")["id"]
        conversation = store.create_conversation(workspace, "Recovery")["id"]
        task = store.create_task(workspace, "Create output", None, conversation)["id"]
        path = tmp_path / workspace / "outputs" / "draft.txt"
        path.parent.mkdir(parents=True)
        path.write_text("Uncommitted output", encoding="utf-8")
        store.save_artifact(workspace, task, "draft", path, {}, "Recovery draft.txt")
        store.stage_task_completion(workspace, task, "failed", None, "Recovery pending", None)
        store.set_task(workspace, task, "recovery_failed")
        base = f"/api/workspaces/{workspace}"
        assert client.get(base + f"/tasks/{task}").json()["artifacts"] == []
        assert client.get(base + "/artifacts/draft").status_code == 404
        assert client.get(base + "/artifacts/draft/download").status_code == 404
        assert client.get(base + "/search", params={"q": "draft"}).json()["artifacts"] == []
        assert client.post(base + "/artifacts/draft/conversation").status_code == 409
        assert client.post(base + "/tasks", json={
            "instruction": "Next", "conversation_id": conversation,
        }).status_code == 409
        assert path.is_file() and model.calls == 0


@pytest.mark.parametrize("legacy", [False, True])
def test_upload_crash_recovery_removes_only_unregistered_managed_files(tmp_path, legacy):
    store = Store(tmp_path)
    workspace = store.create_workspace("Uploads")["id"]
    retained = store.add_document(workspace, "Existing.txt", "source", b"keep")["id"]
    store.archive_document(workspace, retained)
    directory = tmp_path / workspace / "documents"
    unmanaged = directory / "manual-backup.txt"
    unmanaged.write_text("keep manually managed file", encoding="utf-8")
    child = multiprocessing.get_context("spawn").Process(
        target=_crash_upload, args=(str(tmp_path), workspace, legacy),
    )
    child.start()
    child.join(30)
    if child.is_alive():
        child.terminate()
        child.join(5)
        pytest.fail("Upload crash fixture did not reach the parser")
    assert child.exitcode == 73
    assert len(list(directory.iterdir())) == 3
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert len(list(directory.iterdir())) == 2
        assert unmanaged.read_text(encoding="utf-8") == "keep manually managed file"
        assert Path(store.document(workspace, retained)["path"]).read_bytes() == b"keep"
        response = client.post(f"/api/workspaces/{workspace}/documents", data={
            "operation_id": "stable-upload",
        }, files={"file": ("attempt.txt", b"upload content")})
        assert response.status_code == 201
        assert len(store.documents(workspace)) == 1
        assert len(list(directory.iterdir())) == 3
        with store.connect() as conn:
            assert conn.execute("SELECT count(*) FROM pending_document_imports").fetchone()[0] == 0


def test_legacy_task_schema_migrates_and_seed_default_stays_on_sample(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Legacy")["id"]
    task = store.create_task(workspace, "Old", None)["id"]
    store.finish_task(workspace, task, "completed")
    custom = store.add_document(workspace, "custom-form.xlsx", "template", template(".xlsx"))
    with store.connect() as conn:
        conn.execute("ALTER TABLE tasks DROP COLUMN supplementary_document_ids")
        conn.execute("DROP TABLE task_operations")
        conn.execute("DROP TABLE pending_document_imports")
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert client.get(f"/api/workspaces/{workspace}/tasks/{task}").json()[
            "supplementary_document_ids"
        ] == []
        first = client.post(f"/api/workspaces/{workspace}/seed").json()
        second = client.post(f"/api/workspaces/{workspace}/seed").json()
        assert first["default_template_id"] == second["default_template_id"]
        assert second["default_template_id"] != custom["id"]
