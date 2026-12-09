import pytest
from fastapi.testclient import TestClient

from folio.api import create_app
from folio.config import Settings
from folio.storage.common import uid

EMPTY = {"documents": [], "memories": [], "artifacts": [], "conversations": []}


@pytest.fixture
def search_app(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        yield client, app.state.store


def _search(client, workspace, q, **params):
    response = client.get(f"/api/workspaces/{workspace}/search", params={"q": q, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _artifact(store, workspace, task, name, report):
    artifact_id = uid()
    path = store.root / workspace / f"{artifact_id}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("已核对原件。", encoding="utf-8")
    store.save_artifact(workspace, task, artifact_id, path, report, name)
    return artifact_id


def test_workspace_search_groups_and_isolation(search_app):
    client, store = search_app
    workspace = store.create_workspace("采购")["id"]
    other = store.create_workspace("财务")["id"]
    expected = {}
    for space in (workspace, other):
        doc = store.add_document(
            space, "资料.txt", "source", ("首行\n\n" + "前文" * 100 + "发票 24 元").encode()
        )
        archived = store.add_document(space, "过期.txt", "source", "发票已作废".encode())
        store.archive_document(space, archived["id"])
        label_match = store.remember(space, "发票联系人", "办公室")
        value_match = store.remember(space, "交接方式", "随发票交接")
        conversation = store.create_conversation(space, "发票整理")
        task = store.create_task(space, "核对资料", None, conversation["id"])["id"]
        name_match = _artifact(store, space, task, "发票汇总.txt", {"title": "核对结果"})
        summary_match = _artifact(store, space, task, "已填写清单.txt", {"summary": "发票 24 元"})
        old = _artifact(store, space, task, "发票旧底稿.txt", {})
        _artifact(store, space, task, "最终底稿.txt", {"base_artifact_id": old})
        expected[space] = (
            doc,
            label_match,
            value_match,
            conversation,
            task,
            name_match,
            summary_match,
        )

    for space, records in expected.items():
        doc, label_match, value_match, conversation, task, name_match, summary_match = records
        data = _search(client, space, "  发票  ")
        [hit] = data["documents"]
        snippet = hit.pop("snippet")
        assert len(snippet) <= 146 and snippet.startswith("…") and snippet.endswith("发票 24 元")
        assert hit == {
            "document_id": doc["id"],
            "name": "资料.txt",
            "role": "source",
            "offset": 2,
            "address": "line:2/offset:0",
        }
        preview = client.get(
            f"/api/workspaces/{space}/documents/{doc['id']}",
            params={"offset": hit["offset"], "address": hit["address"], "limit": 1},
        ).json()
        assert preview["blocks"][0]["text"].endswith("发票 24 元")
        assert data["memories"] == [value_match, label_match]
        assert data["artifacts"] == [
            {
                "id": artifact,
                "name": name,
                "summary": summary,
                "task_id": task,
                "conversation_id": conversation["id"],
            }
            for artifact, name, summary in (
                (summary_match, "已填写清单.txt", "发票 24 元"),
                (name_match, "发票汇总.txt", "核对结果"),
            )
        ]
        assert data["conversations"] == [
            {"id": conversation["id"], "title": "发票整理", "template_id": None}
        ]


def test_workspace_search_empty_and_unknown_workspace(search_app):
    client, store = search_app
    workspace = store.create_workspace("采购")["id"]
    store.remember(workspace, "邮箱", "team@example.test")
    assert _search(client, workspace, "") == EMPTY
    assert _search(client, workspace, " \t\n") == EMPTY
    assert _search(client, workspace, "不存在的内容") == EMPTY
    assert client.get("/api/workspaces/missing/search").status_code == 404


def test_workspace_search_limit_and_unicode_matching(search_app):
    client, store = search_app
    workspace = store.create_workspace("Rechnungen")["id"]
    store.add_document(workspace, "Details.txt", "source", b"Stra\xc3\x9fe\n" * 55)
    store.remember(workspace, "Straße", "1")
    store.create_conversation(workspace, "Straße")
    task = store.create_task(workspace, "Ordnen", None)["id"]
    legacy = _artifact(store, workspace, task, "Liste.txt", {"operations": ["Straße ergänzt"]})

    assert len(_search(client, workspace, "STRASSE")["documents"]) == 10
    for limit, expected in ((-1, 1), (5000, 50)):
        data = _search(client, workspace, "STRASSE", limit=limit)
        assert len(data["documents"]) == expected
        assert data["memories"][0]["label"] == "Straße"
        assert data["conversations"][0]["title"] == "Straße"
        assert data["artifacts"][0]["id"] == legacy
        assert data["artifacts"][0]["conversation_id"] is None


def test_workspace_search_accepts_a_long_literal_value(search_app):
    client, store = search_app
    workspace = store.create_workspace("采购")["id"]
    value = "入库数据" * 60 + "%_"
    memory = store.remember(workspace, "收货记录", value)
    assert _search(client, workspace, value)["memories"] == [memory]
    assert _search(client, workspace, "%%") == EMPTY


def test_workspace_search_reuses_document_fallback(search_app):
    client, store = search_app
    workspace = store.create_workspace("采购")["id"]
    doc = store.add_document(workspace, "年度记录.txt", "source", "首行\n年度销售预测".encode())
    query = "年度销售复盘"
    assert store.search_sources(workspace, [query], 10) == []
    assert _search(client, workspace, query)["documents"] == [
        {
            "document_id": doc["id"],
            "name": "年度记录.txt",
            "role": "source",
            "offset": 1,
            "address": "line:1/offset:0",
            "snippet": "年度销售预测",
        }
    ]
