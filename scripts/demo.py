"""Seed four-format campus documents and templates, then optionally run one filling task."""

import argparse
import json
import time
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/campus-demo-result.docx"))
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()

    with httpx.Client(base_url=args.url, timeout=30) as client:
        response = client.post(
            "/api/workspaces", json={"name": "23组校园项目申报材料（演示）"}
        )
        response.raise_for_status()
        workspace = response.json()["id"]
        base = f"/api/workspaces/{workspace}"

        seeded = client.post(base + "/seed")
        seeded.raise_for_status()
        seed_info = seeded.json()
        template_id = seed_info["default_template_id"]

        task_body = {
            "instruction": "根据我的校园资料填写这份结题登记表，阶段研发总结控制在120字以内。",
            "template_id": template_id,
        }
        print(
            json.dumps(
                {
                    "workspace": workspace,
                    "seeded": seed_info,
                    "task_endpoint": base + "/tasks",
                    "task_body": task_body,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if args.prepare_only:
            return

        started = time.monotonic()
        response = client.post(base + "/tasks", json=task_body)
        if response.status_code == 503:
            raise SystemExit(response.json()["detail"])
        response.raise_for_status()
        task_id = response.json()["id"]
        deadline = started + args.timeout
        while time.monotonic() < deadline:
            response = client.get(base + "/tasks/" + task_id)
            response.raise_for_status()
            task = response.json()
            if pending := task.get("file_confirmation"):
                # This demo is authorized to fill only the seeded default template.
                approved = {file["id"] for file in pending["files"]} == {template_id}
                decision = client.post(f"{base}/tasks/{task_id}/file-confirmation", json={
                    "id": pending["id"], "approved": approved,
                })
                if decision.status_code != 409:
                    decision.raise_for_status()
                if not approved:
                    raise SystemExit("Agent 请求修改演示模板之外的文件，已拒绝")
            if task["status"] in {"failed", "interrupted"}:
                raise SystemExit(task["error"])
            if task["status"] == "completed":
                if not task["artifacts"]:
                    raise SystemExit(task["result"]["message"])
                artifact = task["artifacts"][0]
                response = client.get(artifact["download_url"])
                response.raise_for_status()
                target = args.output.with_suffix(Path(artifact["name"]).suffix)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(response.content)
                elapsed = round(time.monotonic() - started, 2)
                print(f"已保存：{target.resolve()}（耗时 {elapsed}s）")
                print(json.dumps(artifact["report"], ensure_ascii=False, indent=2))
                return
            time.sleep(0.8)
        raise SystemExit(f"等待超时，可继续查询 {base}/tasks/{task_id}")


if __name__ == "__main__":
    main()
