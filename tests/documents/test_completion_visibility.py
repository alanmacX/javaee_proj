from threading import Event

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from workflow_support import ScriptedModel, wait_task

from folio.api import create_app
from folio.config import Settings
from folio.services import task_completion


def test_terminal_status_is_cancel_safe_and_releases_capacity_before_cleanup_callback(
    tmp_path, monkeypatch
):
    entered, release = Event(), Event()
    original = task_completion.finalize_turn

    def pause_cleanup(store, workspace, task, *, completed, **options):
        state = store.task(workspace, task)
        if completed and state["status"] == "completed" and state["request"] == "First":
            entered.set()
            assert release.wait(15)
        return original(store, workspace, task, completed=completed, **options)

    monkeypatch.setattr(task_completion, "finalize_turn", pause_cleanup)
    model = ScriptedModel(
        model="local",
        api_key="dummy",
        responses=[
            AIMessage(content="First done"),
            AIMessage(content="Second done"),
            AIMessage(content="Third"),
        ],
    )
    settings = Settings(data_dir=tmp_path, api_key="", task_workers=1, max_queued_tasks=0)
    app = create_app(settings, model)
    with TestClient(app) as client:
        first_ws = app.state.store.create_workspace("First")["id"]
        second_ws = app.state.store.create_workspace("Second")["id"]
        first_base, second_base = [f"/api/workspaces/{ws}" for ws in (first_ws, second_ws)]
        first = client.post(first_base + "/tasks", json={"instruction": "First"}).json()["id"]
        try:
            assert entered.wait(10)
            assert wait_task(client, first_base, first)["status"] == "completed"
            cancelled = client.post(f"{first_base}/tasks/{first}/cancel")
            assert cancelled.status_code == 200 and cancelled.json()["status"] == "completed"
            second = client.post(second_base + "/tasks", json={"instruction": "Second"})
            assert second.status_code == 202, second.text
            assert (
                client.post(second_base + "/tasks", json={"instruction": "Excess"}).status_code
                == 429
            )
        finally:
            release.set()
        assert wait_task(client, second_base, second.json()["id"])["status"] == "completed"
        third = client.post(first_base + "/tasks", json={"instruction": "Third"})
        assert third.status_code == 202
        assert wait_task(client, first_base, third.json()["id"])["status"] == "completed"
        assert model.calls == 3
