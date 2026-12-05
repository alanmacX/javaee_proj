from fastapi.testclient import TestClient

from folio.api import create_app
from folio.config import Settings


def test_history_pages_are_stable_scoped_and_load_evidence_on_demand(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("A")["id"]
        other = store.create_workspace("B")["id"]
        conversation = store.create_conversation(workspace, "History")["id"]
        base = f"/api/workspaces/{workspace}"
        url = f"{base}/conversations/{conversation}"
        field = {
            "address": "code",
            "value": "007",
            "sources": [{"document_id": "source", "address": "line:0", "quote": "original quote"}],
        }
        report = {"kind": "extraction", "fields": [field], "missing": ["quantity"]}

        def add_turn(number):
            task = store.create_task(workspace, str(number), None, conversation)
            artifact = f"file-{number}"
            store.save_artifact(
                workspace, task["id"], artifact, tmp_path / f"{artifact}.json", report, "data.json"
            )
            # Old tasks may still contain a complete copy of the report in their result.
            store.finish_task(
                workspace,
                task["id"],
                "completed",
                result={"message": "Done", "artifacts": [{"report": report}]},
            )
            return task["id"]

        ids = [add_turn(i) for i in range(5)]
        first = client.get(url, params={"limit": 2}).json()
        assert [t["id"] for t in first["tasks"]] == ids[-2:]
        assert first["next_before"] == ids[-2]
        task = first["tasks"][-1]
        assert task["result"] == {"message": "Done"}
        summary = task["artifacts"][0]
        assert summary["report"]["missing"] == ["quantity"]
        assert summary["report"]["field_count"] == summary["report"]["source_count"] == 1
        assert "fields" not in summary["report"]
        assert client.get(f"{base}/artifacts/{summary['id']}").json()["report"] == report

        add_turn(5)
        middle = client.get(url, params={"limit": 2, "before": first["next_before"]}).json()
        last = client.get(url, params={"limit": 2, "before": middle["next_before"]}).json()
        assert [t["id"] for t in last["tasks"] + middle["tasks"]] == ids[:-2]
        assert last["next_before"] is None

        for space in (workspace, other):
            other_conversation = store.create_conversation(space, "Separate")["id"]
            foreign = store.create_task(space, "private", None, other_conversation)
            assert client.get(url, params={"before": foreign["id"]}).status_code == 404
        foreign_url = f"/api/workspaces/{other}/conversations/{conversation}"
        assert client.get(foreign_url).status_code == 404
