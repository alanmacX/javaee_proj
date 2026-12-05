import io
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from openpyxl import load_workbook
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.errors import NotFoundError
from folio.services import classification
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch


def _instruction(quote, source_task_id=None):
    return Citation(document_id="task_input", address="request", quote=quote,
                    source_task_id=source_task_id)


def _extracted_history(store):
    workspace = store.create_workspace("History")["id"]
    conversation = store.create_conversation(workspace, "History")["id"]
    first = store.create_task(workspace, "Name Maple", None, conversation)["id"]
    store.finish_task(workspace, first, "completed")
    second = store.create_task(workspace, "Extract the earlier name", None, conversation)["id"]
    result = DocumentTools(store, workspace, second).extract([
        Patch(address="Name", value="Maple", sources=[_instruction("Maple", first)])
    ])
    store.finish_task(workspace, second, "completed")
    return workspace, first, second, result["artifact_id"]


def _export_row(client, workspace):
    response = client.get(f"/api/workspaces/{workspace}/extractions/export")
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content), data_only=True)
    try:
        rows = list(book.active.values)
        return dict(zip(rows[1], rows[2], strict=True))
    finally:
        book.close()


def test_extraction_api_and_export_identify_the_source_instruction(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        store = app.state.store
        workspace, first, second, artifact = _extracted_history(store)
        [record] = client.get(f"/api/workspaces/{workspace}/extractions").json()
        assert record["source_task_id"] == first
        assert record["task_id"] == second
        assert record["artifact_id"] == artifact
        exported = _export_row(client, workspace)
        assert exported["来源任务"] == first
        assert exported["执行任务"] == second
        assert exported["来源文件"] == "来源指令"
        assert exported["原文"] == "Maple"
        foreign = store.create_workspace("Other")["id"]
        assert client.get(f"/api/workspaces/{foreign}/tasks/{first}").status_code == 404
        assert client.get(f"/api/workspaces/{foreign}/extractions").json() == []


def test_old_extractions_and_conversations_upgrade_without_inventing_provenance(tmp_path):
    store = Store(tmp_path)
    workspace, first, second, _ = _extracted_history(store)
    with store.connect() as conn:
        conn.execute("ALTER TABLE extractions DROP COLUMN source_task_id")
        conn.execute("DROP INDEX conversations_by_origin")
        conn.execute("ALTER TABLE conversations DROP COLUMN origin_task_id")
        conn.execute("DROP TABLE pending_task_completions")
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        [record] = client.get(f"/api/workspaces/{workspace}/extractions").json()
        assert record["source_task_id"] is None
        assert record["task_id"] == second and second != first
        assert app.state.store.conversations(workspace)[0]["origin_task_id"] is None
        assert app.state.store.pending_task_completion(workspace, second) is None
        exported = _export_row(client, workspace)
        assert exported["来源任务"] == "轮次未知"
        assert exported["来源文件"] == "历史指令（轮次未知）"


def test_unthreaded_artifact_can_be_claimed_once_and_continued_through_api(tmp_path):
    model = ScriptedModel(model="offline", api_key="dummy", responses=[])
    app = create_app(Settings(data_dir=tmp_path), model)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
        store = app.state.store
        workspace = store.create_workspace("Unthreaded")["id"]
        foreign = store.create_workspace("Other")["id"]
        template = store.add_document(workspace, "Form.txt", "source",
                                      b"Name: {{name}}\nRole: {{role}}\n")["id"]
        first = store.create_task(workspace, "Name Maple", None)["id"]
        result = DocumentTools(store, workspace, first).fill(template, [
            Patch(address="line:0/offset:0", value="Maple", sources=[_instruction("Maple")])
        ])
        store.finish_task(workspace, first, "completed")
        artifact = result["artifact_id"]
        base = f"/api/workspaces/{workspace}"
        endpoint = f"{base}/artifacts/{artifact}/conversation"
        assert client.post(
            f"/api/workspaces/{foreign}/artifacts/{artifact}/conversation"
        ).status_code == 404
        gate = Barrier(2)

        def claim(_):
            gate.wait(timeout=10)
            return client.post(endpoint)

        replies = list(executor.map(claim, range(2)))
        assert [response.status_code for response in replies] == [200, 200]
        conversation = replies[0].json()["id"]
        assert replies[1].json()["id"] == conversation
        assert replies[0].json()["origin_task_id"] == first
        assert len(store.conversations(workspace)) == 1
        assert store.task(workspace, first)["conversation_id"] is None
        assert store.recent_artifacts(workspace, conversation)[0]["id"] == artifact
        model.responses = [call("fill_template", {
            "template_id": template,
            "patches": [{"address": "line:1/offset:0", "value": "Clerk",
                         "sources": [_instruction("Clerk").model_dump()]}],
        }, 1), AIMessage(content="Completed")]
        queued = client.post(base + "/tasks", json={
            "instruction": "Role Clerk", "conversation_id": conversation,
            "base_artifact_id": artifact,
        })
        assert queued.status_code == 202, queued.text
        final = wait_task(client, base, queued.json()["id"])
        assert final["status"] == "completed", final
        [output] = final["artifacts"]
        downloaded = client.get(output["download_url"])
        assert downloaded.text == "Name: Maple\nRole: Clerk\n"
        next_claim = client.post(f"{base}/artifacts/{output['id']}/conversation").json()
        assert next_claim["id"] == conversation
        derived_task = store.create_task(workspace, "Use the original name", None,
                                         conversation)["id"]
        citation = _instruction("Maple", first)
        DocumentTools(store, workspace, derived_task).cite([citation])
        assert citation.source_task_id == first
        store.finish_task(workspace, derived_task, "completed")
        unrelated = store.create_conversation(workspace, "Unrelated")["id"]
        denied = client.post(base + "/tasks", json={
            "instruction": "Continue", "conversation_id": unrelated,
            "base_artifact_id": artifact,
        })
        assert denied.status_code == 422


def test_extraction_storage_rejects_foreign_source_task(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    foreign = store.create_workspace("Other")["id"]
    source = store.create_task(foreign, "Private text", None)["id"]
    task = store.create_task(workspace, "Extract", None)["id"]
    record = {
        "field_name": "Text", "field_value": "Private", "document_id": "task_input",
        "document_name": "来源指令", "address": "request", "quote": "Private",
        "source_task_id": source,
    }
    with pytest.raises(NotFoundError, match="来源任务"):
        store.save_artifact(workspace, task, "invalid", tmp_path / "unused.json", {},
                            "unused.json", [record])
    assert store.artifacts(workspace, task) == []


def test_upload_parsing_does_not_hold_database_write_lock(tmp_path, monkeypatch):
    import folio.documents

    parse = folio.documents.parse
    started, release = Event(), Event()

    def slow(path):
        if path.read_bytes() == b"slow upload":
            started.set()
            assert release.wait(15)
        return parse(path)

    monkeypatch.setattr(folio.documents, "parse", slow)
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
        workspace = app.state.store.create_workspace("Uploads")["id"]
        upload = executor.submit(
            client.post, f"/api/workspaces/{workspace}/documents",
            data={"operation_id": "slow"}, files={"file": ("slow.txt", b"slow upload")},
        )
        try:
            assert started.wait(10)
            write = executor.submit(client.post, "/api/workspaces", json={"name": "Other"})
            assert write.result(timeout=3).status_code == 201
        finally:
            release.set()
        assert upload.result(timeout=10).status_code == 201


def test_parallel_uploads_recheck_receipt_and_remove_unused_parsed_files(tmp_path, monkeypatch):
    import folio.documents

    parse = folio.documents.parse
    gate = Barrier(2)

    def together(path):
        gate.wait(timeout=10)
        return parse(path)

    monkeypatch.setattr(folio.documents, "parse", together)
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
        workspace = app.state.store.create_workspace("Uploads")["id"]

        def upload(_):
            return client.post(
                f"/api/workspaces/{workspace}/documents", data={"operation_id": "same"},
                files={"file": ("same.txt", b"same content")},
            )

        results = list(executor.map(upload, range(2)))
        assert [result.status_code for result in results] == [201, 201]
        assert results[0].json() == results[1].json()
        assert len(app.state.store.documents(workspace)) == 1
        assert len(list((tmp_path / workspace / "documents").iterdir())) == 1


def test_failed_upload_parse_leaves_no_receipt_or_file(tmp_path, monkeypatch):
    import folio.documents

    def failed(_):
        raise ValueError("Unable to parse")

    monkeypatch.setattr(folio.documents, "parse", failed)
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        workspace = app.state.store.create_workspace("Uploads")["id"]
        response = client.post(
            f"/api/workspaces/{workspace}/documents", data={"operation_id": "failed"},
            files={"file": ("failed.txt", b"bad content")},
        )
        assert response.status_code == 422
        assert app.state.store.documents(workspace) == []
        assert list((tmp_path / workspace / "documents").iterdir()) == []
        with app.state.store.connect() as conn:
            assert conn.execute("SELECT count(*) FROM document_operations").fetchone()[0] == 0


def test_seed_restoration_reimports_archived_item_once(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as executor:
        store = app.state.store
        workspace = store.create_workspace("Examples")["id"]
        base = f"/api/workspaces/{workspace}"
        assert client.post(base + "/seed").status_code == 201
        templates = [item for item in store.documents(workspace) if item["role"] == "template"]
        removed = templates[0]
        assert client.delete(base + f"/documents/{removed['id']}").status_code == 200
        gate = Barrier(2)

        def restore(_):
            gate.wait(timeout=10)
            return client.post(base + "/seed")

        responses = list(executor.map(restore, range(2)))
        assert all(response.status_code == 201 for response in responses)
        assert sum(response.json()["added_templates"] for response in responses) == 1
        visible = [item for item in store.documents(workspace) if item["role"] == "template"]
        assert len(visible) == 2
        assert {item["name"] for item in visible} == {item["name"] for item in templates}
        assert removed["id"] not in {item["id"] for item in visible}
        # Retrying an old ordinary upload is not an explicit restore request.
        original = store.add_document(workspace, "ordinary.txt", "source", b"data",
                                      operation_id="ordinary")
        store.archive_document(workspace, original["id"])
        replayed = store.add_document(workspace, "ordinary.txt", "source", b"data",
                                      operation_id="ordinary")
        assert replayed["id"] == original["id"]
        assert original["id"] not in {item["id"] for item in store.documents(workspace)}


def test_classification_blocks_deleting_only_selected_documents(tmp_path, monkeypatch):
    started, release = Event(), Event()

    def controlled(model, doc, metadata):
        started.set()
        assert release.wait(15)
        return {"doc_type": "Classified", "data_types": ["text"], "summary": "Checked"}

    monkeypatch.setattr(classification, "_classify", controlled)
    app = create_app(Settings(data_dir=tmp_path), object())
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Classify")["id"]
        foreign = store.create_workspace("Other")["id"]
        ids = [store.add_document(workspace, f"{i}.txt", "source", b"sample")["id"]
               for i in range(3)]
        base = f"/api/workspaces/{workspace}"
        job = client.post(base + "/classify", json={"document_ids": ids[:2]}).json()["id"]
        try:
            assert started.wait(10)
            denied = client.delete(base + f"/documents/{ids[0]}")
            assert denied.status_code == 409 and "分类" in denied.text
            assert client.delete(base + f"/documents/{ids[2]}").status_code == 200
            assert client.delete(
                f"/api/workspaces/{foreign}/documents/{ids[0]}"
            ).status_code == 404
        finally:
            release.set()
        deadline = monotonic() + 10
        while monotonic() < deadline:
            result = client.get(base + f"/classify/{job}").json()
            if result["status"] not in {"queued", "running"}:
                break
            sleep(0.02)
        assert result["status"] == "completed" and len(result["items"]) == 2
        assert all(store.document(workspace, doc)["doc_type"] == "Classified" for doc in ids[:2])
        assert client.delete(base + f"/documents/{ids[0]}").status_code == 200
        with pytest.raises(NotFoundError):
            store.create_classification(workspace, [ids[0]])
