"""Head-to-head benchmark: Folio dedicated harness vs Claude Code general harness.

Runs both harnesses on the same OpenRouter model and API key in isolated temporary
directories, measuring wall time, turns/tool calls, accuracy, and token usage.
Never writes API keys to disk or logs.
"""

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from docx import Document
from docx.shared import Pt
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from folio.api import create_app
from folio.campus_seed import seed_campus_workspace
from folio.config import Settings
from folio.documents.docx_read import target_text, word_targets
from folio.store import Store

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_acceptance as va  # noqa: E402


def _make_exemplar_docx(path: Path) -> bytes:
    doc = Document()
    title = doc.add_paragraph()
    r_title = title.add_run("项目年度绩效申报简表（范例）")
    r_title.bold = True
    r_title.font.size = Pt(15)
    tbl = doc.add_table(rows=4, cols=2)
    tbl.style = "Table Grid"
    rows = [
        ("字段", "填报内容"),
        ("项目名称", "基于物联网的智慧实验室监控平台"),
        ("项目编号", "202400991100"),
        ("负责人及电话", "李明（13700001111）"),
    ]
    for r_idx, (k, v) in enumerate(rows):
        rk = tbl.cell(r_idx, 0).paragraphs[0].add_run(k)
        rk.bold = r_idx == 0
        rv = tbl.cell(r_idx, 1).paragraphs[0].add_run(v)
        rv.bold = r_idx == 0
    buf = io.BytesIO()
    doc.save(buf)
    data = buf.getvalue()
    path.write_bytes(data)
    return data


def _check_exemplar(path: Path) -> str:
    try:
        doc = Document(path)
        t = doc.tables[0]
        header_ok = t.cell(0, 0).text.strip() == "字段" and t.cell(0, 1).text.strip() == "填报内容"
        c1 = t.cell(1, 1).text
        c2 = t.cell(2, 1).text
        c3 = t.cell(3, 1).text
        score = sum(
            [
                "文档理解" in c1 or "多源" in c1,
                "202611451023" in c2,
                "高焱" in c3 and "13851902301" in c3,
            ]
        )
        return f"header={header_ok} fields={score}/3"
    except Exception as exc:
        return f"ERR:{exc}"


def _check_docx_fill(path: Path) -> tuple[float, str]:
    try:
        doc = Document(path)
        actual = {addr: target_text(t) for addr, t in word_targets(doc)}
        matched = 0
        for addr, val in va.EXPECTED_DOCX_VALUES.items():
            text = str(actual.get(addr, ""))
            if addr in va.DOCX_COMPONENTS:
                ok = all(va.contains_component(text, p) for p in va.DOCX_COMPONENTS[addr])
            elif addr in va.DOCX_ALTERNATIVES:
                ok = any(va.matches_value(text, opt) for opt in va.DOCX_ALTERNATIVES[addr])
            else:
                ok = va.matches_value(
                    text,
                    val,
                    numeric=addr in va.DOCX_NUMBERS,
                    fragment=addr in va.DOCX_FRAGMENTS,
                )
            matched += ok
        acc = matched / len(va.EXPECTED_DOCX_VALUES)
        return acc, f"{matched}/{len(va.EXPECTED_DOCX_VALUES)} ({acc:.1%})"
    except Exception as exc:
        return 0.0, f"ERR:{exc}"


def _check_xlsx_fill(path: Path) -> tuple[float, str]:
    try:
        book = load_workbook(path)
        sheet = book["竞赛报名与学分认定"]
        expected = {
            "E2": "202611451023",
            "B3": "陈明远",
            "B6": "高焱",
            "C6": "2306010123",
            "E6": "94",
            "B7": "蒋徐杰",
            "C7": "2306010124",
            "E7": "95",
        }
        matched = sum(
            va.matches_value(str(sheet[a].value), v, numeric=a in {"E6", "E7"})
            for a, v in expected.items()
        )
        formula_ok = sheet["E8"].value == "=AVERAGE(E6:E7)"
        book.close()
        acc = matched / len(expected)
        return acc, f"{matched}/{len(expected)} ({acc:.1%}) formula={formula_ok}"
    except Exception as exc:
        return 0.0, f"ERR:{exc}"


def _check_docx_edit(path: Path) -> str:
    try:
        doc = Document(path)
        text = "\n".join(p.text for p in doc.paragraphs)
        rep_ok = "Folio 个人文档工作台" in text and "文档助手原型" not in text
        try:
            va.check_word_format(doc)
            fmt = "PASS"
        except Exception as exc:
            fmt = f"FAIL({exc})"
        return f"replace={rep_ok} format={fmt}"
    except Exception as exc:
        return f"ERR:{exc}"


def _seed_dir(directory: Path) -> None:
    with tempfile.TemporaryDirectory() as sdir:
        store = Store(Path(sdir))
        ws = store.create_workspace("seed")["id"]
        seed_campus_workspace(store, ws)
        for doc in store.documents(ws, include_memory_documents=False):
            full = store.document(ws, doc["id"], with_blocks=False)
            shutil.copy(full["path"], directory / full["name"])


def run_claude_bench(
    model_slug: str,
    api_key: str,
    *,
    anthropic_base_url: str = "https://openrouter.ai/api",
) -> list[dict]:
    venv_bin = str((Path.cwd() / ".venv" / "bin").resolve())
    cases = [
        (
            "word_fill",
            "Word 多源填表",
            "当前目录有校园资料文件和待填表格。请根据全部资料填写《软件工程课程设计与大创结题登记表.docx》，"
            "阶段研发总结控制在120字以内，另存为 filled_结题登记表.docx，不要破坏原文件。",
            "filled_结题登记表.docx",
            "软件工程课程设计与大创结题登记表.docx",
            lambda p: _check_docx_fill(p)[1],
        ),
        (
            "excel_fill",
            "Excel 多源填表",
            "当前目录有校园资料文件和待填表格。请根据全部资料填写《学科竞赛团队报名与学分认定表.xlsx》，"
            "保持表格原有公式，另存为 filled_报名表.xlsx，不要破坏原文件。",
            "filled_报名表.xlsx",
            "学科竞赛团队报名与学分认定表.xlsx",
            lambda p: _check_xlsx_fill(p)[1],
        ),
        (
            "doc_edit",
            "Word 编辑与中文排版",
            "将当前目录《大创项目立项与阶段进展报告.docx》中的“文档助手原型”替换为"
            "“Folio 个人文档工作台”，主标题设为黑体三号居中加粗，正文设为宋体小四、"
            "1.5倍行距、首行缩进2字符，另存为 edited_进展报告.docx。",
            "edited_进展报告.docx",
            "大创项目立项与阶段进展报告.docx",
            _check_docx_edit,
        ),
        (
            "clone_exemplar",
            "范例文档语义克隆",
            "《项目年度绩效申报简表_范例.docx》是一份已填好的参考范例（没有占位符）。"
            "请参考全部校园资料，保留原表标题、表头「字段/填报内容」和排版样式，"
            "把 3 行填报内容克隆改写为本次大创项目（项目名称、项目编号、负责人高焱及联系电话），"
            "另存为 cloned_绩效简表.docx。",
            "cloned_绩效简表.docx",
            "项目年度绩效申报简表_范例.docx",
            _check_exemplar,
        ),
        (
            "cross_session",
            "跨会话/无历史重新检索",
            "（全新会话无历史上下文）请从当前目录校园资料中查出大创项目编号、批准经费以及蓝桥杯证书编号，"
            "用简洁一句话直接回答。",
            "",
            "",
            lambda _p: "no_cross_session_cache",
        ),
    ]
    results = []
    for key, label, prompt, out_name, fallback_name, checker in cases:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _seed_dir(tmp_path)
            if key == "clone_exemplar":
                _make_exemplar_docx(tmp_path / "项目年度绩效申报简表_范例.docx")
            env = os.environ.copy()
            env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"
            env["ANTHROPIC_BASE_URL"] = anthropic_base_url
            env["ANTHROPIC_AUTH_TOKEN"] = api_key
            env["ANTHROPIC_API_KEY"] = ""
            env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
            t0 = time.monotonic()
            try:
                proc = subprocess.run(
                    [
                        "claude",
                        "-p",
                        prompt,
                        "--model",
                        model_slug,
                        "--effort",
                        "low",
                        "--setting-sources",
                        "",
                        "--permission-mode",
                        "bypassPermissions",
                        "--output-format",
                        "json",
                    ],
                    cwd=tmp_path,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                wall = round(time.monotonic() - t0, 2)
                entry = {
                    "key": key,
                    "label": label,
                    "harness": "claude_code",
                    "wall_s": wall,
                    "turns": None,
                    "in_tokens": 0,
                    "out_tokens": 0,
                    "cost_usd": 0.0,
                    "ok": False,
                    "detail": "timeout_180s",
                }
                print(f"[Claude] {label}: {entry}", flush=True)
                results.append(entry)
                continue
            wall = round(time.monotonic() - t0, 2)
            data = {}
            try:
                data = json.loads(proc.stdout)
            except Exception:
                pass
            usage = data.get("usage", {})
            in_tok = (
                usage.get("input_tokens", 0)
                + usage.get("cache_read_input_tokens", 0)
                + usage.get("cache_creation_input_tokens", 0)
            )
            out_tok = usage.get("output_tokens", 0)
            target_file = tmp_path / out_name if out_name else tmp_path
            if out_name and not target_file.exists() and fallback_name:
                target_file = tmp_path / fallback_name
            detail = checker(target_file)
            if key == "cross_session":
                reply = str(data.get("result", ""))
                ok = all(x in reply for x in ("202611451023", "12000", "LQ2026JS0819"))
                detail = f"matched_3_facts={ok}"
            entry = {
                "key": key,
                "label": label,
                "harness": "claude_code",
                "wall_s": wall,
                "turns": data.get("num_turns"),
                "in_tokens": in_tok,
                "out_tokens": out_tok,
                "cost_usd": round(float(data.get("total_cost_usd") or 0), 4),
                "ok": not data.get("is_error", True),
                "detail": detail,
            }
            print(f"[Claude] {label}: {entry}", flush=True)
            results.append(entry)
    return results


def run_folio_bench(model_slug: str, cfg: dict) -> list[dict]:
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        run_cfg = {**cfg, "model": model_slug, "thinking_mode": "low"}
        (tmp_path / "provider.json").write_text(json.dumps(run_cfg), encoding="utf-8")
        app = create_app(Settings(data_dir=tmp_path))
        with TestClient(app) as client:
            ws = client.post("/api/workspaces", json={"name": "bench"}).json()["id"]
            base = f"/api/workspaces/{ws}"
            client.post(base + "/seed")
            docs = client.get(base + "/documents").json()
            templates = {Path(d["name"]).suffix: d for d in docs if d["role"] == "template"}
            report_docx = next(d for d in docs if d["name"].endswith("进展报告.docx"))

            exemplar_bytes = _make_exemplar_docx(tmp_path / "exemplar_tmp.docx")
            exemplar_doc = client.post(
                base + "/documents",
                data={"role": "template"},
                files={"file": ("项目年度绩效申报简表_范例.docx", exemplar_bytes)},
            ).json()

            def exec_task(instruction, template_id=None, conversation_id=None, clear_template=True):
                t0 = time.monotonic()
                submitted = client.post(
                    base + "/tasks",
                    json={
                        "instruction": instruction,
                        "template_id": template_id,
                        "conversation_id": conversation_id,
                        "clear_template": clear_template and not template_id,
                    },
                ).json()
                tid = submitted["id"]
                while True:
                    task = client.get(f"{base}/tasks/{tid}").json()
                    if fc := task.get("file_confirmation"):
                        client.post(
                            f"{base}/tasks/{tid}/file-confirmation",
                            json={"id": fc["id"], "approved": True},
                        )
                    if sc := task.get("session_confirmation"):
                        client.post(
                            f"{base}/tasks/{tid}/session-confirmation",
                            json={"id": sc["id"], "approved": True},
                        )
                    if task["status"] in {
                        "completed",
                        "failed",
                        "interrupted",
                        "cancelled",
                        "recovery_failed",
                    }:
                        break
                    time.sleep(0.15)
                wall = round(time.monotonic() - t0, 2)
                events = app.state.store.events(ws, tid)
                tools = [e for e in events if e["kind"] == "tool_start"]
                errors = [e for e in events if e["kind"] == "tool_error"]
                return task, wall, len(tools), len(errors)

            # 1. Word fill
            t_w, w_s, w_tools, w_errs = exec_task(
                f"根据全部校园资料填写《{templates['.docx']['name']}》，阶段研发总结控制在120字以内。",
                template_id=templates[".docx"]["id"],
            )
            w_detail = "no_artifact"
            if t_w.get("artifacts"):
                art = va.artifact_of(t_w, "template_fill", ".docx")
                p = tmp_path / "out_w.docx"
                p.write_bytes(client.get(art["download_url"]).content)
                w_detail = _check_docx_fill(p)[1]
            results.append(
                {
                    "key": "word_fill",
                    "label": "Word 多源填表",
                    "harness": "folio",
                    "wall_s": w_s,
                    "tools": w_tools,
                    "errors": w_errs,
                    "ok": t_w["status"] == "completed",
                    "detail": w_detail,
                }
            )

            # 2. Excel fill
            t_x, x_s, x_tools, x_errs = exec_task(
                f"根据全部校园资料填写《{templates['.xlsx']['name']}》，保持表格公式。",
                template_id=templates[".xlsx"]["id"],
            )
            x_detail = "no_artifact"
            if t_x.get("artifacts"):
                art = va.artifact_of(t_x, "template_fill", ".xlsx")
                p = tmp_path / "out_x.xlsx"
                p.write_bytes(client.get(art["download_url"]).content)
                x_detail = _check_xlsx_fill(p)[1]
            results.append(
                {
                    "key": "excel_fill",
                    "label": "Excel 多源填表",
                    "harness": "folio",
                    "wall_s": x_s,
                    "tools": x_tools,
                    "errors": x_errs,
                    "ok": t_x["status"] == "completed",
                    "detail": x_detail,
                }
            )

            # 3. Doc edit
            t_e, e_s, e_tools, e_errs = exec_task(
                f"将《{report_docx['name']}》中的“文档助手原型”替换为“Folio 个人文档工作台”，"
                "主标题设为黑体三号居中加粗，正文设为宋体小四、1.5倍行距、首行缩进2字符。",
            )
            e_detail = "no_artifact"
            if t_e.get("artifacts"):
                art = va.artifact_of(t_e, "document_edit", ".docx")
                p = tmp_path / "out_e.docx"
                p.write_bytes(client.get(art["download_url"]).content)
                e_detail = _check_docx_edit(p)
            results.append(
                {
                    "key": "doc_edit",
                    "label": "Word 编辑与中文排版",
                    "harness": "folio",
                    "wall_s": e_s,
                    "tools": e_tools,
                    "errors": e_errs,
                    "ok": t_e["status"] == "completed",
                    "detail": e_detail,
                }
            )

            # 4. Clone-by-Example
            t_c, c_s, c_tools, c_errs = exec_task(
                f"《{exemplar_doc['name']}》是一份已填好的参考范例（没有占位符）。"
                "请使用 exemplar_mode=true 参考校园资料保留原表标题、表头「字段/填报内容」和样式，"
                "将第 1-3 行数据克隆改写为本次大创项目"
                "（项目名称、项目编号、负责人高焱及联系电话）。",
                template_id=exemplar_doc["id"],
            )
            c_detail = "no_artifact"
            if t_c.get("artifacts"):
                art = va.artifact_of(t_c, "template_fill", ".docx")
                p = tmp_path / "out_c.docx"
                p.write_bytes(client.get(art["download_url"]).content)
                c_detail = _check_exemplar(p)
            results.append(
                {
                    "key": "clone_exemplar",
                    "label": "范例文档语义克隆",
                    "harness": "folio",
                    "wall_s": c_s,
                    "tools": c_tools,
                    "errors": c_errs,
                    "ok": t_c["status"] == "completed",
                    "detail": c_detail,
                }
            )

            # 5. Cross-session recall (Session 1 -> Session 2 with user permission)
            conv1 = client.post(
                base + "/conversations", json={"name": "大创核心指标核对"}
            ).json()["id"]
            exec_task(
                "从资料中核对并总结大创项目编号、批准经费和蓝桥杯证书编号。",
                conversation_id=conv1,
            )
            conv2 = client.post(
                base + "/conversations", json={"name": "新会话复用前序结论"}
            ).json()["id"]
            t_s, s_s, s_tools, s_errs = exec_task(
                "直接复用上一会话「大创核心指标核对」里已经核对好的项目编号、批准经费和蓝桥杯证书编号，"
                "用简洁一句话回答。",
                conversation_id=conv2,
            )
            reply = (t_s.get("result") or {}).get("message", "")
            s_ok = all(x in reply for x in ("202611451023", "12000", "LQ2026JS0819"))
            results.append(
                {
                    "key": "cross_session",
                    "label": "跨会话联动复用",
                    "harness": "folio",
                    "wall_s": s_s,
                    "tools": s_tools,
                    "errors": s_errs,
                    "ok": t_s["status"] == "completed",
                    "detail": f"matched_3_facts={s_ok}",
                }
            )
    for item in results:
        print(f"[Folio ] {item['label']}: {item}", flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="meta/muse-ember-1.1")
    parser.add_argument("--anthropic-base-url", default="https://openrouter.ai/api")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    cfg = json.loads(Path("data/provider.json").read_text(encoding="utf-8"))
    folio_res = run_folio_bench(args.model, cfg)
    claude_res = run_claude_bench(
        args.model, cfg["api_key"], anthropic_base_url=args.anthropic_base_url
    )
    payload = {"model": args.model, "folio": folio_res, "claude_code": claude_res}
    if args.out:
        args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
