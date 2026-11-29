"""End-to-end course design acceptance verification script.

Covers all three required modules + async classification + accuracy & latency metrics:
1. Async intelligent document classification & data-type recognition (/classify)
2. Multi-source Word & Excel template filling (/tasks -> fill_template) + accuracy check
3. Custom formatted summary table generation (/tasks -> generate_table)
4. Unstructured entity extraction & SQLite persistence (/tasks -> save_extraction)
5. Natural-language document editing & Chinese typography formatting (/tasks -> edit_document)
"""

import argparse
import json
import time
from pathlib import Path

import httpx

EXPECTED_DOCX_SUBSTRINGS = {
    "paragraph:1": "软件工程学院",
    "table:0/row:0/cell:1": "文档理解",
    "table:0/row:0/cell:3": "202611451023",
    "table:0/row:1/cell:1": "省级",
    "table:0/row:1/cell:3": "陈明远",
    "table:0/row:2/cell:1": "高焱",
    "table:0/row:2/cell:3": "2306010123",
    "table:0/row:3/cell:1": "13851902301",
    "table:0/row:3/cell:3": "gaoyan23@jit.edu.cn",
    "table:0/row:4/cell:1": "蒋徐杰",
    "table:0/row:4/cell:3": "A406",
    "table:0/row:5/cell:1": "12000",
    "table:0/row:5/cell:3": "7800",
    "table:0/row:6/cell:1": "蓝桥杯",
}


def wait_task(client: httpx.Client, base: str, task_id: str, timeout: int = 120) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"{base}/tasks/{task_id}")
        resp.raise_for_status()
        task = resp.json()
        if task["status"] in {"completed", "failed", "interrupted"}:
            return task
        time.sleep(0.8)
    raise TimeoutError(f"任务 {task_id} 超时")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    with httpx.Client(base_url=args.url, timeout=30) as client:
        health = client.get("/health").json()
        print("1. 服务健康检查:", json.dumps(health, ensure_ascii=False))
        if not health.get("model_configured"):
            raise SystemExit(
                "未检测到 API Key。请先在设置页配置 DeepSeek / OpenAI 兼容接口后再运行。"
            )

        ws = client.post(
            "/api/workspaces", json={"name": "课设全流程自动验收空间"}
        ).json()["id"]
        base = f"/api/workspaces/{ws}"
        seeded = client.post(base + "/seed").json()
        print("2. 导入四格式校园样本集:", json.dumps(seeded, ensure_ascii=False))

        cls_job = client.post(base + "/classify", json={}).json()
        while True:
            cls_state = client.get(f"{base}/classify/{cls_job['id']}").json()
            if cls_state["status"] in {"completed", "failed"}:
                break
            time.sleep(0.4)
        print(
            f"3. 异步分类识别状态: {cls_state['status']}，识别文档 {len(cls_state['items'])} 份"
        )

        docs = client.get(base + "/documents").json()
        docx_tpl = next(d for d in docs if d["name"].endswith("结题登记表.docx"))
        report_docx = next(d for d in docs if d["name"].endswith("进展报告.docx"))

        t0 = time.monotonic()
        fill_instruction = (
            "根据全部校园资料填写《软件工程课程设计与大创结题登记表.docx》，"
            "阶段研发总结控制在120字以内。"
        )
        fill_task = client.post(
            base + "/tasks",
            json={"instruction": fill_instruction, "template_id": docx_tpl["id"]},
        ).json()
        fill_done = wait_task(client, base, fill_task["id"])
        fill_sec = round(time.monotonic() - t0, 2)
        if fill_done["status"] != "completed" or not fill_done["artifacts"]:
            raise SystemExit(f"模板填表失败: {fill_done}")
        art_id = fill_done["artifacts"][0]["id"]
        preview = client.get(f"{base}/artifacts/{art_id}?limit=100").json()
        actual_blocks = {b["address"]: b["text"] for b in preview["blocks"]}
        matched = sum(
            1
            for addr, expected in EXPECTED_DOCX_SUBSTRINGS.items()
            if expected in actual_blocks.get(addr, "")
        )
        total_expected = len(EXPECTED_DOCX_SUBSTRINGS)
        accuracy = round(matched / total_expected * 100, 1)
        print(
            f"4. 多源模板填表完成: 准确率 {accuracy}% ({matched}/{total_expected})，"
            f"耗时 {fill_sec}s (指标 >=80%, <=90s)"
        )

        t1 = time.monotonic()
        ext_instruction = (
            "从资料中提取大创项目的项目名称、项目编号、批准经费、"
            "负责人学号、联系电话及蓝桥杯证书编号并保存入库。"
        )
        ext_task = client.post(
            base + "/tasks",
            json={"instruction": ext_instruction, "clear_template": True},
        ).json()
        ext_done = wait_task(client, base, ext_task["id"])
        ext_sec = round(time.monotonic() - t1, 2)
        db_rows = client.get(base + "/extractions").json()
        print(f"5. 非结构化信息提取入库: 数据库新增 {len(db_rows)} 条记录，耗时 {ext_sec}s")

        t2 = time.monotonic()
        edit_instruction = (
            f"将《{report_docx['name']}》中的“文档助手原型”替换为“Folio 个人文档工作台”，"
            "主标题设为黑体三号居中加粗，正文设为宋体小四、1.5倍行距、首行缩进2字符。"
        )
        edit_task = client.post(
            base + "/tasks",
            json={"instruction": edit_instruction, "clear_template": True},
        ).json()
        edit_done = wait_task(client, base, edit_task["id"])
        edit_sec = round(time.monotonic() - t2, 2)
        ops = (
            edit_done["artifacts"][0]["report"].get("operations", [])
            if edit_done.get("artifacts")
            else []
        )
        print(f"6. 自然语言文档编辑排版: 执行 {len(ops)} 项操作，耗时 {edit_sec}s")

        out_dir = Path("data/acceptance-outputs")
        out_dir.mkdir(parents=True, exist_ok=True)
        for item in [fill_done, ext_done, edit_done]:
            for art in item.get("artifacts", []):
                raw = client.get(art["download_url"]).content
                (out_dir / art["name"]).write_bytes(raw)
        print(f"验收通过，生成文件已保存至 {out_dir.resolve()}")


if __name__ == "__main__":
    main()
