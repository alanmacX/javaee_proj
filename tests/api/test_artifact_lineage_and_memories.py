from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from folio.api import create_app
from folio.config import Settings
from folio.tools import DocumentTools


@pytest.fixture
def workspace_client(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("版本与记忆测试")["id"]
        yield client, store, workspace


def _xlsx_bytes(wb: Workbook) -> bytes:
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _tool(store, workspace, task_id, name):
    return next(
        tool for tool in DocumentTools(store, workspace, task_id).as_tools() if tool.name == name
    )


def test_cross_task_version_lineage_and_branched_leaf_edits(workspace_client):
    client, store, workspace = workspace_client
    wb = Workbook()
    sheet = wb.active
    sheet.title = "登记"
    sheet.append(["项目名称", "{{项目名称}}"])
    sheet.append(["负责人", "{{负责人}}"])
    sheet.append(["日期", "{{日期}}"])
    template = store.add_document(workspace, "登记表.xlsx", "template", _xlsx_bytes(wb))
    source = store.add_document(
        workspace,
        "立项说明.txt",
        "source",
        "项目名称：智能表格助手\n负责人：张同学\n日期：2026-05-20".encode("utf-8"),
    )
    sources = [
        {
            "document_id": source["id"],
            "address": "line:0/offset:0",
            "quote": "项目名称：智能表格助手",
        }
    ]

    task1 = store.create_task(workspace, "先填项目名称", template["id"])["id"]
    v1_res = _tool(store, workspace, task1, "fill_template").invoke(
        {
            "template_id": template["id"],
            "patches": [{"address": "登记!B1", "value": "智能表格助手", "sources": sources}],
            "missing_items": [{"description": "负责人缺失", "targets": [{"address": "登记!B2"}]}],
        }
    )
    assert "error" not in v1_res
    store.finish_task(workspace, task1, "completed")
    v1_id = v1_res["artifact_id"]

    # First branch from v1: in-task manual edit -> v2
    v2_resp = client.post(
        f"/api/workspaces/{workspace}/artifacts/{v1_id}/edit",
        json={
            "edits": [{"address": "登记!B2", "value": "张同学"}],
            "resolved_missing": ["负责人缺失"],
        },
    )
    assert v2_resp.status_code == 201, v2_resp.text
    v2_id = v2_resp.json()["id"]

    # Second branch from v1: cross-task continuation -> v3 (fills date, retains missing owner)
    task2 = store.create_task(
        workspace, "基于初版补齐日期", template["id"], base_artifact_id=v1_id
    )["id"]
    v3_res = _tool(store, workspace, task2, "fill_template").invoke(
        {
            "template_id": template["id"],
            "base_artifact_id": v1_id,
            "patches": [{"address": "登记!B3", "value": "2026-05-20", "sources": sources}],
            "missing_items": [{"description": "负责人缺失", "targets": [{"address": "登记!B2"}]}],
        }
    )
    assert "error" not in v3_res, v3_res
    store.finish_task(workspace, task2, "completed")
    v3_id = v3_res["artifact_id"]

    preview = client.get(f"/api/workspaces/{workspace}/artifacts/{v3_id}").json()
    versions = preview["versions"]
    assert [(v["version"], v["id"], v["link_type"], v["is_leaf"]) for v in versions] == [
        (1, v1_id, "initial", False),
        (2, v2_id, "edit", True),
        (3, v3_id, "continue", True),
    ]
    by_id = {v["id"]: v for v in versions}
    assert by_id[v1_id]["parent_id"] is None
    assert by_id[v1_id]["filled_count"] == 1
    assert by_id[v1_id]["missing_count"] == 1

    assert by_id[v2_id]["parent_id"] == v1_id
    assert by_id[v2_id]["manual_count"] == 1
    assert by_id[v2_id]["filled_count"] == 2
    assert by_id[v2_id]["delta_filled"] == 1
    assert by_id[v2_id]["missing_count"] == 0

    assert by_id[v3_id]["parent_id"] == v1_id
    assert by_id[v3_id]["filled_count"] == 2
    assert by_id[v3_id]["delta_filled"] == 1
    assert by_id[v3_id]["request_summary"] == "基于初版补齐日期"

    # Non-leaf v1 is locked against edits, while branched leaf v2 remains editable.
    assert (
        client.post(
            f"/api/workspaces/{workspace}/artifacts/{v1_id}/edit",
            json={"edits": [{"address": "登记!B1", "value": "改名"}], "resolved_missing": []},
        ).status_code
        == 409
    )
    v2_leaf_edit = client.post(
        f"/api/workspaces/{workspace}/artifacts/{v2_id}/edit",
        json={"edits": [{"address": "登记!B3", "value": "2026-05-21"}], "resolved_missing": []},
    )
    assert v2_leaf_edit.status_code == 201, v2_leaf_edit.text
    assert len(v2_leaf_edit.json()["versions"]) == 4


def test_memory_candidates_extract_unique_fields_and_skip_multi_row_lists(workspace_client):
    client, store, workspace = workspace_client
    wb = Workbook()
    info = wb.active
    info.title = "基本信息"
    info.append(["项目名称", "{{项目名称}}"])
    info.append(["负责人", ""])
    info.append(["备注", ""])
    roster = wb.create_sheet("成员表")
    roster.append(["成员姓名", "角色"])
    roster.append(["", ""])
    roster.append(["", ""])

    template = store.add_document(workspace, "申报表.xlsx", "template", _xlsx_bytes(wb))
    source = store.add_document(
        workspace,
        "成员说明.txt",
        "source",
        "项目名称：文档理解平台\n负责人：王同学\n成员：张同学、李同学".encode("utf-8"),
    )
    sources = [
        {
            "document_id": source["id"],
            "address": "line:0/offset:0",
            "quote": "项目名称：文档理解平台",
        }
    ]
    task = store.create_task(workspace, "填写申报表", template["id"])["id"]
    filled = _tool(store, workspace, task, "fill_template").invoke(
        {
            "template_id": template["id"],
            "patches": [
                {"address": "基本信息!B1", "value": "文档理解平台", "sources": sources},
                {"address": "基本信息!B2", "value": "王同学", "sources": sources},
                {"address": "基本信息!B3", "value": "——", "sources": sources},
                {"address": "成员表!A2", "value": "张同学", "sources": sources},
                {"address": "成员表!A3", "value": "李同学", "sources": sources},
            ],
            "missing_items": [],
        }
    )
    assert "error" not in filled
    store.finish_task(workspace, task, "completed")

    preview = client.get(f"/api/workspaces/{workspace}/artifacts/{filled['artifact_id']}").json()
    candidates = preview.get("memory_candidates", [])
    assert [(item["label"], item["value"]) for item in candidates] == [
        ("项目名称", "文档理解平台"),
        ("负责人", "王同学"),
    ]
    # Verify candidate can be persisted into workspace memories cleanly.
    for item in candidates:
        put_resp = client.put(
            f"/api/workspaces/{workspace}/memories",
            json={"label": item["label"], "value": item["value"]},
        )
        assert put_resp.status_code == 200


def test_patch_document_role_promotes_spreadsheet_and_rejects_pdf(workspace_client):
    client, store, workspace = workspace_client
    wb = Workbook()
    wb.active.append(["字段", "内容"])
    spreadsheet = store.add_document(workspace, "普通表格.xlsx", "source", _xlsx_bytes(wb))
    pdf_doc = store.add_document(
        workspace, "附件.txt", "source", "只读资料内容".encode("utf-8")
    )

    ok = client.patch(
        f"/api/workspaces/{workspace}/documents/{spreadsheet['id']}",
        json={"role": "template"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["role"] == "template"

    bad = client.patch(
        f"/api/workspaces/{workspace}/documents/{pdf_doc['id']}",
        json={"role": "template"},
    )
    assert bad.status_code == 422


def test_memory_category_and_session_document_groups(workspace_client):
    client, store, workspace = workspace_client
    put_resp = client.put(
        f"/api/workspaces/{workspace}/memories",
        json={"label": "银行卡号", "value": "6228000011112222333", "category": "财务收款"},
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["category"] == "财务收款"

    memories = client.get(f"/api/workspaces/{workspace}/memories").json()
    assert memories[0]["category"] == "财务收款"

    wb = Workbook()
    wb.active.append(["字段", "内容"])
    wb.active.append(["卡号", ""])
    template = store.add_document(workspace, "报销表.xlsx", "template", _xlsx_bytes(wb))
    source = store.add_document(workspace, "账户说明.txt", "source", "户名：王同学".encode("utf-8"))
    unlinked = store.add_document(workspace, "未关联附件.txt", "source", "待用说明".encode("utf-8"))

    conv = store.create_conversation(workspace, "大创报销")
    task = store.create_task(
        workspace,
        "核对卡号",
        template["id"],
        conversation=conv["id"],
        supplementary_document_ids=[source["id"]],
    )["id"]
    with store.connect() as conn:
        conn.execute("UPDATE tasks SET status='running' WHERE id=?", (task,))
    remember_tool = next(
        t
        for t in DocumentTools(store, workspace, task, suggest_memories=True).as_tools()
        if t.name == "remember_user_fact"
    )
    res = remember_tool.invoke(
        {"label": "联系人电话", "value": "13800001111", "category": "联系方式"}
    )
    assert res["status"] == "pending_user_confirmation"
    store.finish_task(workspace, task, "completed")
    suggestions = store.memory_suggestions(workspace, task)
    assert suggestions[0]["category"] == "联系方式"
    store.decide_memory(workspace, task, suggestions[0]["id"], True)

    memory_items = client.get(f"/api/workspaces/{workspace}/memories").json()
    all_memories = {item["label"]: item for item in memory_items}
    assert all_memories["联系人电话"]["category"] == "联系方式"

    groups_resp = client.get(f"/api/workspaces/{workspace}/documents/sessions")
    assert groups_resp.status_code == 200
    groups = groups_resp.json()
    session_entry = next(item for item in groups["sessions"] if item["id"] == conv["id"])
    assert set(session_entry["document_ids"]) >= {template["id"], source["id"]}
    unlinked_ids = {doc["id"] for doc in groups["unlinked"]}
    assert unlinked["id"] in unlinked_ids
    assert template["id"] not in unlinked_ids


def test_spatial_bbox_annotations_and_visual_blocks(workspace_client):
    from PIL import Image

    from folio.services.documents import annotation_visual_blocks

    client, store, workspace = workspace_client
    img_buf = BytesIO()
    Image.new("RGB", (600, 800), color=(245, 245, 245)).save(img_buf, format="PNG")
    doc = store.add_document(workspace, "审批截图.png", "source", img_buf.getvalue())

    resp = client.post(
        f"/api/workspaces/{workspace}/annotations",
        json={
            "target_kind": "document",
            "target_id": doc["id"],
            "page": 1,
            "bbox": {"x": 0.1, "y": 0.2, "w": 0.4, "h": 0.15},
            "content": "这里盖章日期需要核对",
            "color": "rose",
        },
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    assert created["page"] == 1
    assert created["address"] == "page:1"
    assert created["bbox"] == {"x": 0.1, "y": 0.2, "w": 0.4, "h": 0.15}

    listed = client.get(
        f"/api/workspaces/{workspace}/annotations",
        params={"target_kind": "document", "target_id": doc["id"]},
    ).json()
    assert len(listed) == 1
    assert listed[0]["bbox"] == {"x": 0.1, "y": 0.2, "w": 0.4, "h": 0.15}

    blocks, fallback = annotation_visual_blocks(store, workspace, [created["id"]])
    assert "这里盖章日期需要核对" in fallback
    image_urls = [b["image_url"]["url"] for b in blocks if b.get("type") == "image_url"]
    assert len(image_urls) == 2
    assert all(url.startswith("data:image/jpeg;base64,") for url in image_urls)



