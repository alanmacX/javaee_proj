import json
import multiprocessing
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite import SqliteSaver
from workflow_support import ScriptedModel, call, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.errors import NotFoundError
from folio.services.runtime import TaskCancellation
from folio.services.tasks import run_task
from folio.storage.checkpoints import begin_turn, recover_turns
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch
from folio.tools.models import Derivation, NumericInput


def _crash_after_extraction(root):
    class CrashingModel(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if self.calls == 2:
                os._exit(73)
            return super()._generate(messages, stop, run_manager, **kwargs)

    store = Store(Path(root))
    ws = store.create_workspace("Recovery")["id"]
    conversation = store.create_conversation(ws, "Recovery")["id"]
    model = CrashingModel(model="local", api_key="dummy", responses=[
        AIMessage(content="Completed earlier turn"),
        call("save_extraction", {"fields": [{
            "address": "Total", "value": 7,
            "sources": [{"document_id": "task_input", "address": "request", "quote": "7"}],
        }]}, 1),
    ])
    for instruction in ("Earlier turn", "Record 7"):
        task = store.create_task(ws, instruction, None, conversation)["id"]
        run_task(store, ws, task, perf_counter(), Settings(data_dir=Path(root)), model,
                 TaskCancellation())


def test_process_crash_restores_model_input_and_ledger(tmp_path):
    process = multiprocessing.get_context("spawn").Process(
        target=_crash_after_extraction, args=(str(tmp_path),)
    )
    process.start()
    process.join(45)
    if process.is_alive():
        process.terminate()
        process.join(5)
        pytest.fail("Recovery fixture did not reach the forced exit")
    assert process.exitcode == 73
    model = ScriptedModel(model="local", api_key="dummy", responses=[AIMessage(content="Next")])
    app = create_app(Settings(data_dir=tmp_path, api_key=""), model)
    with TestClient(app) as client:
        store = app.state.store
        ws = store.workspaces()[0]["id"]
        conversation = store.conversations(ws)[0]["id"]
        assert store.extractions(ws) == []
        tasks, _ = store.conversation_tasks(ws, conversation, 20, None)
        assert {task["status"] for task in tasks} == {"completed", "interrupted"}
        base = f"/api/workspaces/{ws}"
        task = client.post(base + "/tasks", json={
            "instruction": "What was recorded?", "conversation_id": conversation,
        }).json()["id"]
        assert wait_task(client, base, task)["status"] == "completed"
        assert model.inputs == [["Earlier turn", "What was recorded?"]]
        assert model.tool_results == [[]]


@pytest.mark.parametrize("state", ["completed", "running", "deleted"])
def test_recovery_commit_window_and_deleted_owners(tmp_path, state):
    store, ws, ops = _ops(tmp_path, "Task")
    with closing(sqlite3.connect(tmp_path / "checkpoints.sqlite")) as connection:
        saver = SqliteSaver(connection)
        config = {"configurable": {"thread_id": ops.task, "checkpoint_ns": ""}}

        def save(value):
            checkpoint = empty_checkpoint()
            checkpoint["channel_values"] = {"value": value}
            saver.put(config, checkpoint, {"source": "input", "step": -1, "parents": {}}, {})

        save("before")
        begin_turn(connection, store, ws, ops.task, ops.task)
        save("after")
        if state == "deleted":
            with store.connect() as conn:
                conn.execute("DELETE FROM tasks WHERE workspace=? AND id=?", (ws, ops.task))
            saver.delete_thread(ops.task)
        elif state == "completed":
            store.finish_task(ws, ops.task, "completed")
        recover_turns(store)
        recover_turns(store)
        recovered = saver.get_tuple(config)
        if state == "deleted":
            assert recovered is None
        else:
            assert recovered.checkpoint["channel_values"]["value"] == (
                "after" if state == "completed" else "before"
            )
        for table in ("folio_turns", "folio_saved_checkpoints", "folio_saved_writes"):
            assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_legacy_interrupted_context_without_journal_is_not_reused(tmp_path):
    store, ws, ops = _ops(tmp_path, "Legacy task")
    store.start_task(ws, ops.task)
    with closing(sqlite3.connect(tmp_path / "checkpoints.sqlite")) as connection:
        saver = SqliteSaver(connection)
        config = {"configurable": {"thread_id": ops.task, "checkpoint_ns": ""}}
        saver.put(config, empty_checkpoint(), {"source": "input", "step": -1, "parents": {}}, {})
        recover_turns(store)
        assert saver.get_tuple(config) is None


def test_running_task_endpoint_never_lists_another_workspace(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        store = app.state.store
        first = store.create_workspace("First")["id"]
        second = store.create_workspace("Second")["id"]
        task = store.create_task(first, "Private instruction", None)
        assert [row["id"] for row in client.get(f"/api/workspaces/{first}/tasks").json()] == [
            task["id"]
        ]
        assert client.get(f"/api/workspaces/{second}/tasks").json() == []
        assert client.get(f"/api/workspaces/{second}/tasks/{task['id']}").status_code == 404
        assert client.get("/api/workspaces/unknown/tasks").status_code == 404


def _ops(tmp_path, instruction):
    store = Store(tmp_path)
    ws = store.create_workspace("Tools")["id"]
    task = store.create_task(ws, instruction, None)["id"]
    return store, ws, DocumentTools(store, ws, task)


def _citation(quote, **kwargs):
    return Citation(document_id="task_input", address="request", quote=quote, **kwargs)


def test_numeric_copy_requires_value_in_verified_evidence(tmp_path):
    store, ws, ops = _ops(tmp_path, "Total count: 125; Amount: １,２５０.５０; 差值−7")
    for value, quote in ((152, "Total count: 125"), (25, "Total count: 125"), (25, "25")):
        with pytest.raises(ValueError, match="数值与引用原文不匹配"):
            ops.extract([Patch(address="Total", value=value, sources=[_citation(quote)])])
    for value, quote in ((125, "Total count: 125"), (1250.5, "１,２５０.５０"), (-7, "差值−7")):
        result = ops.extract([Patch(address="Total", value=value, sources=[_citation(quote)])])
        assert result["report"]["fields"][0]["value"] == value
    assert len(store.artifacts(ws, ops.task)) == 3


def test_arithmetic_requires_verified_inputs_and_matching_result(tmp_path):
    _, _, ops = _ops(tmp_path, "First: 10 items; second: 5 items")
    derivation = Derivation(operation="sum", output_unit="items", inputs=[
        NumericInput(value=10, unit="items", sources=[_citation("First: 10")]),
        NumericInput(value=5, unit="items", sources=[_citation("second: 5")]),
    ])
    patch = Patch(address="Total", value=15, sources=[_citation("First: 10")],
                  derivation=derivation)
    report = ops.extract([patch])["report"]
    assert report["fields"][0]["derivation"]["operation"] == "sum"
    with pytest.raises(ValueError, match="推导结果不匹配"):
        ops.extract([patch.model_copy(update={"value": 16})])
    wrong_input = derivation.model_copy(update={"inputs": [
        derivation.inputs[0], derivation.inputs[1].model_copy(update={"value": 6})
    ]})
    with pytest.raises(ValueError, match="数值与引用原文不匹配"):
        ops.extract([patch.model_copy(update={"value": 16, "derivation": wrong_input})])


@pytest.mark.parametrize("suffix", [".txt", ".md"])
def test_text_continuation_retains_values_types_and_source_turns(tmp_path, suffix):
    store = Store(tmp_path)
    ws = store.create_workspace("Text")["id"]
    conversation = store.create_conversation(ws, "Text")["id"]
    document = store.add_document(ws, "Form" + suffix, "source",
                                  b"Name: {{name}}; Role: {{role}}\nCount: {{count}}\n")["id"]
    first = store.create_task(ws, "Name Maple", None, conversation)["id"]
    ops = DocumentTools(store, ws, first)
    initial = ops.fill(document, [Patch(address="line:0/offset:0/slot:0", value="Maple",
                                      sources=[_citation("Maple")])])
    preview = ops.read(initial["artifact_id"], kind="artifact", include_structure=True)
    structure = preview["structure"]
    assert [slot["address"] for slot in structure["text_slots"]] == [
        "line:0/offset:0/slot:1", "line:1/offset:0",
    ]
    store.finish_task(ws, first, "completed")
    second = store.create_task(ws, "Role Clerk; count pending", None, conversation,
                               base_artifact_id=initial["artifact_id"])["id"]
    ops = DocumentTools(store, ws, second)
    with pytest.raises(ValueError):
        ops.fill(document, [Patch(address="line:1/offset:0", value="pending", data_type="number",
                                  sources=[_citation("pending")])])
    final = ops.fill(document, [Patch(address="line:0/offset:0/slot:1", value="Clerk",
                                    sources=[_citation("Clerk")])])
    entry = store.artifact(ws, final["artifact_id"])
    assert Path(entry["path"]).read_text(encoding="utf-8") == (
        "Name: Maple; Role: Clerk\nCount: {{count}}\n"
    )
    sources = [patch["sources"][0] for patch in json.loads(entry["report"])["patches"]]
    assert [source["source_task_id"] for source in sources] == [first, second]


def test_instruction_citation_cannot_cross_workspace_or_conversation(tmp_path):
    store, ws, ops = _ops(tmp_path, "Current 7")
    foreign = store.create_workspace("Foreign")["id"]
    other = store.create_task(foreign, "Secret 5", None)["id"]
    with pytest.raises(NotFoundError):
        ops.cite([_citation("Secret 5", source_task_id=other)])
    other = store.create_task(ws, "Unrelated 5", None)["id"]
    store.finish_task(ws, other, "completed")
    with pytest.raises(ValueError, match="同一对话"):
        ops.cite([_citation("Unrelated 5", source_task_id=other)])


@pytest.mark.parametrize("instruction", [
    "今后填表时请记住我的导师是陈老师。",
    "我的导师是陈老师。请记住，下次填表要用。",
])
def test_structured_memory_consent_does_not_depend_on_word_order(tmp_path, instruction):
    store = Store(tmp_path)
    ws = store.create_workspace("Memory")["id"]
    task = store.create_task(ws, instruction, None, allow_memory=True)["id"]
    DocumentTools(store, ws, task).remember("导师", "陈老师")
    assert store.memories(ws)[0]["value"] == "陈老师"
