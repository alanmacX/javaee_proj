"""Live turn-by-turn comparison demo: Folio server vs local Claude Code.

Sends identical natural everyday Chinese prompts to both the live Folio HTTP
server and local `claude -p --output-format stream-json --verbose`, prints
per-step latency deltas (`t+Xs (+dYs)`), renders PNG screenshots of both
harnesses' deliverables, and writes `presentation/live-demo-trace.md` and
`presentation/live-demo-showcase.html`. Never prints or writes API keys.
"""

import argparse
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import httpx

from folio.documents.render import render_document_pages

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark_vs_claude_code as bm  # noqa: E402

DEFAULT_FOLIO_URL = "http://127.0.0.1:8000"
DEFAULT_ANTHROPIC_URL = "https://api.scnet.cn/api/llm/anthropic"
OUTPUT_DIR = Path("presentation/demo_outputs")


def _fmt_event_summary(kind: str, payload: dict) -> str:
    if kind == "assistant_message":
        text = str(payload.get("text", "")).strip().replace("\n", " ")
        return f"模型输出: {text[:160]}" + ("..." if len(text) > 160 else "")
    if kind == "tool_start":
        return f"调用工具 {payload.get('name', '?')}"
    if kind == "tool_end":
        return f"工具完成 {payload.get('name', '?')}"
    if kind == "tool_error":
        reason = payload.get("reason") or payload.get("error", "")
        return f"工具拒绝 {payload.get('name', '?')}: {reason}"
    if kind == "file_confirmation":
        target = payload.get("summary") or payload.get("tool") or "写文件"
        return f"请求用户写入授权 ({target})"
    if kind == "session_confirmation":
        names = [s.get("title", "") for s in (payload.get("sessions") or [])]
        return f"请求跨会话联动授权: {', '.join(names) or '前序会话'}"
    if kind == "model_summary":
        summary = (payload.get("public_summary") or {}).get("text", "")
        return f"思考摘要: {str(summary)[:120]}"
    if kind == "usage":
        return (
            f"tokens: in={payload.get('input_tokens', 0)} "
            f"out={payload.get('output_tokens', 0)}"
        )
    if kind == "delegation":
        return f"委派子代理: {payload.get('subagent_type', '')}"
    if kind == "status":
        return f"状态变更 -> {payload.get('status', '')}"
    return json.dumps(payload, ensure_ascii=False)[:140]


def _run_folio_task(
    client: httpx.Client,
    folio_url: str,
    ws: str,
    instruction: str,
    *,
    template_id: str | None = None,
    conversation_id: str | None = None,
    clear_template: bool = True,
) -> dict:
    base = f"/api/workspaces/{ws}"
    headers = {"Origin": folio_url}
    t0 = time.monotonic()
    last_t = t0
    submitted = client.post(
        f"{base}/tasks",
        headers=headers,
        json={
            "instruction": instruction,
            "template_id": template_id,
            "conversation_id": conversation_id,
            "clear_template": clear_template and not template_id,
        },
    )
    submitted.raise_for_status()
    tid = submitted.json()["id"]

    cursor = 0
    steps = []
    approved_fc: set[int] = set()
    approved_sc: set[int] = set()
    task: dict = {}

    while True:
        ev_resp = client.get(f"{base}/tasks/{tid}/events", params={"after": cursor})
        ev_resp.raise_for_status()
        for ev in ev_resp.json():
            cursor = max(cursor, ev["seq"])
            now = time.monotonic()
            dt = now - last_t
            last_t = now
            kind = ev["kind"]
            payload = ev.get("payload") or {}
            summary = _fmt_event_summary(kind, payload)
            line = f"t+{now - t0:5.2f}s (+{dt:5.2f}s) | [{kind}] {summary}"
            print(f"    [Folio ] {line}", flush=True)
            steps.append(
                {
                    "t_s": round(now - t0, 2),
                    "delta_s": round(dt, 2),
                    "kind": kind,
                    "summary": summary,
                }
            )

        t_resp = client.get(f"{base}/tasks/{tid}")
        t_resp.raise_for_status()
        task = t_resp.json()

        if (fc := task.get("file_confirmation")) and fc["id"] not in approved_fc:
            approved_fc.add(fc["id"])
            client.post(
                f"{base}/tasks/{tid}/file-confirmation",
                headers=headers,
                json={"id": fc["id"], "approved": True},
            ).raise_for_status()
            now = time.monotonic()
            dt = now - last_t
            last_t = now
            msg = f"t+{now - t0:5.2f}s (+{dt:5.2f}s) | [user_approve] 自动确认写文件授权"
            print(f"    [Folio ] {msg}", flush=True)
            steps.append(
                {
                    "t_s": round(now - t0, 2),
                    "delta_s": round(dt, 2),
                    "kind": "user_approve",
                    "summary": "自动确认写文件授权",
                }
            )

        if (sc := task.get("session_confirmation")) and sc["id"] not in approved_sc:
            approved_sc.add(sc["id"])
            client.post(
                f"{base}/tasks/{tid}/session-confirmation",
                headers=headers,
                json={"id": sc["id"], "approved": True},
            ).raise_for_status()
            now = time.monotonic()
            dt = now - last_t
            last_t = now
            msg = f"t+{now - t0:5.2f}s (+{dt:5.2f}s) | [user_approve] 自动确认跨会话联动授权"
            print(f"    [Folio ] {msg}", flush=True)
            steps.append(
                {
                    "t_s": round(now - t0, 2),
                    "delta_s": round(dt, 2),
                    "kind": "user_approve",
                    "summary": "自动确认跨会话联动授权",
                }
            )

        terminal = {"completed", "failed", "interrupted", "cancelled", "recovery_failed"}
        if task["status"] in terminal:
            break
        time.sleep(0.12)

    wall = round(time.monotonic() - t0, 2)
    result_obj = task.get("result") or {}
    reply = str(result_obj.get("message", "")).strip()
    usage = dict(result_obj.get("usage") or {})
    if not usage:
        u_ev = [
            ev["payload"]
            for ev in client.get(f"{base}/tasks/{tid}/events", params={"after": 0}).json()
            if ev.get("kind") == "usage" and isinstance(ev.get("payload"), dict)
        ]
        usage = {
            "input_tokens": sum(int(x.get("input_tokens") or 0) for x in u_ev),
            "output_tokens": sum(int(x.get("output_tokens") or 0) for x in u_ev),
            "total_tokens": sum(int(x.get("total_tokens") or 0) for x in u_ev),
            "llm_calls": len(u_ev),
        }
    tool_calls = sum(1 for s in steps if s["kind"] == "tool_start")
    return {
        "wall_s": wall,
        "status": task.get("status"),
        "tool_calls": tool_calls,
        "in_tokens": int(usage.get("input_tokens") or 0),
        "out_tokens": int(usage.get("output_tokens") or 0),
        "total_tokens": int(usage.get("total_tokens") or 0),
        "llm_calls": int(usage.get("llm_calls") or 0),
        "steps": steps,
        "reply": reply,
        "artifacts": task.get("artifacts") or [],
    }


def _summarize_tool_input(name: str, inp: dict) -> str:
    if name == "Bash":
        cmd = str(inp.get("command", "")).strip().replace("\n", " ")
        return f"$ {cmd[:140]}" + ("..." if len(cmd) > 140 else "")
    return json.dumps(inp, ensure_ascii=False)[:140]


def _run_claude_stream(
    prompt: str,
    model_slug: str,
    api_key: str,
    anthropic_base_url: str,
    work_dir: Path,
    *,
    timeout_s: int = 180,
) -> dict:
    venv_bin = str((Path.cwd() / ".venv" / "bin").resolve())
    env = os.environ.copy()
    env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"
    env["ANTHROPIC_BASE_URL"] = anthropic_base_url
    env["ANTHROPIC_AUTH_TOKEN"] = api_key
    env["ANTHROPIC_API_KEY"] = ""
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"

    t0 = time.monotonic()
    last_t = t0
    steps = []
    assistant_texts: list[str] = []
    final_result = ""
    turns = None
    usage: dict = {}
    is_error = False

    proc = subprocess.Popen(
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
            "stream-json",
            "--verbose",
        ],
        cwd=work_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    try:
        for raw_line in proc.stdout:
            if time.monotonic() - t0 > timeout_s:
                proc.kill()
                raise subprocess.TimeoutExpired("claude", timeout_s)
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                ev = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            now = time.monotonic()
            dt = now - last_t
            etype = ev.get("type", "")
            if etype == "assistant":
                last_t = now
                msg = ev.get("message") or {}
                for block in msg.get("content") or []:
                    btype = block.get("type")
                    if btype == "text":
                        txt = str(block.get("text", "")).strip()
                        if txt:
                            assistant_texts.append(txt)
                            short = txt.replace("\n", " ")[:160]
                            line = f"t+{now - t0:5.2f}s (+{dt:5.2f}s) | [assistant_text] {short}"
                            print(f"    [Claude] {line}", flush=True)
                            steps.append(
                                {
                                    "t_s": round(now - t0, 2),
                                    "delta_s": round(dt, 2),
                                    "kind": "assistant_text",
                                    "summary": txt,
                                }
                            )
                            dt = 0.0
                    elif btype == "tool_use":
                        tname = block.get("name", "?")
                        tsum = _summarize_tool_input(tname, block.get("input") or {})
                        line = (
                            f"t+{now - t0:5.2f}s (+{dt:5.2f}s) | [tool_use:{tname}] {tsum}"
                        )
                        print(f"    [Claude] {line}", flush=True)
                        steps.append(
                            {
                                "t_s": round(now - t0, 2),
                                "delta_s": round(dt, 2),
                                "kind": f"tool_use:{tname}",
                                "summary": tsum,
                            }
                        )
                        dt = 0.0
            elif etype == "user":
                last_t = now
                msg = ev.get("message") or {}
                for block in msg.get("content") or []:
                    if block.get("type") == "tool_result":
                        is_err = bool(block.get("is_error"))
                        content = block.get("content", "")
                        if isinstance(content, list):
                            parts = [
                                str(c.get("text", ""))
                                for c in content
                                if isinstance(c, dict)
                            ]
                            content = " ".join(parts)
                        snippet = str(content).strip().replace("\n", " ")[:120]
                        label = "tool_error" if is_err else "tool_result"
                        line = f"t+{now - t0:5.2f}s (+{dt:5.2f}s) | [{label}] {snippet}"
                        print(f"    [Claude] {line}", flush=True)
                        steps.append(
                            {
                                "t_s": round(now - t0, 2),
                                "delta_s": round(dt, 2),
                                "kind": label,
                                "summary": snippet,
                            }
                        )
                        dt = 0.0
            elif etype == "result":
                last_t = now
                turns = ev.get("num_turns")
                usage = ev.get("usage") or {}
                is_error = bool(ev.get("is_error"))
                final_result = str(ev.get("result", "")).strip()
                info = f"turns={turns} is_error={is_error}"
                line = f"t+{now - t0:5.2f}s (+{dt:5.2f}s) | [result] {info}"
                print(f"    [Claude] {line}", flush=True)
                steps.append(
                    {
                        "t_s": round(now - t0, 2),
                        "delta_s": round(dt, 2),
                        "kind": "result",
                        "summary": f"turns={turns}, is_error={is_error}",
                    }
                )
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        wall = round(time.monotonic() - t0, 2)
        return {
            "wall_s": wall,
            "turns": turns,
            "usage": usage,
            "is_error": True,
            "steps": steps,
            "reply": "\n\n".join(assistant_texts) or "(timeout)",
        }

    wall = round(time.monotonic() - t0, 2)
    reply = final_result or ("\n\n".join(assistant_texts) if assistant_texts else "(empty)")
    return {
        "wall_s": wall,
        "turns": turns,
        "usage": usage,
        "is_error": is_error,
        "steps": steps,
        "reply": reply,
    }


def _discover_claude_output(
    work_dir: Path, before_mtimes: dict[str, int], suffix: str
) -> tuple[Path | None, bool]:
    candidates = [
        p
        for p in work_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() == suffix
        and not p.name.startswith("~$")
    ]
    created = [p for p in candidates if p.name not in before_mtimes]
    if created:
        created.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        return created[0], False
    modified = [
        p
        for p in candidates
        if p.name in before_mtimes and p.stat().st_mtime_ns != before_mtimes[p.name]
    ]
    if modified:
        modified.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        return modified[0], True
    return None, False


def _save_and_render(
    src_file: Path,
    dest_file: Path,
    render_cache: Path,
    png_prefix: str,
    out_dir: Path,
) -> list[Path]:
    shutil.copy2(src_file, dest_file)
    rendered = render_document_pages(dest_file, render_cache, dpi=150, max_pages=10)
    saved_pngs: list[Path] = []
    for idx, page_path in enumerate(rendered, start=1):
        target = out_dir / f"{png_prefix}_p{idx}.png"
        shutil.copy2(page_path, target)
        saved_pngs.append(target)
    return saved_pngs


def _check_server(folio_url: str) -> dict:
    with urllib.request.urlopen(f"{folio_url}/api/settings", timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


def _render_showcase_html(
    out_html: Path,
    model_slug: str,
    folio_url: str,
    cards: list[dict],
) -> None:
    cards_html: list[str] = []
    for c in cards:
        f_imgs = "".join(
            f'<img src="demo_outputs/{html.escape(p.name)}" '
            f'alt="Folio 成果截图 {idx}" />'
            for idx, p in enumerate(c["folio_pngs"], start=1)
        )
        c_imgs = "".join(
            f'<img src="demo_outputs/{html.escape(p.name)}" '
            f'alt="Claude Code 成果截图 {idx}" />'
            for idx, p in enumerate(c["claude_pngs"], start=1)
        )
        shots_block = ""
        if f_imgs or c_imgs:
            shots_block = f"""
            <div class="shots-grid">
              <div class="shot-col">
                <div class="shot-head folio">Folio 生成文件效果（原件未改）</div>
                <div class="shot-list">{f_imgs or '<p class="empty">无图像输出</p>'}</div>
              </div>
              <div class="shot-col">
                <div class="shot-head claude">Claude Code 输出文件效果</div>
                <div class="shot-list">{c_imgs or '<p class="empty">未找到输出文件</p>'}</div>
              </div>
            </div>
            """

        f_tl = "\n".join(
            f"<li><code>t+{s['t_s']:.2f}s (+{s['delta_s']:.2f}s)</code> "
            f"[{html.escape(s['kind'])}] {html.escape(str(s['summary'])[:180])}</li>"
            for s in c["folio_steps"]
        )
        c_tl = "\n".join(
            f"<li><code>t+{s['t_s']:.2f}s (+{s['delta_s']:.2f}s)</code> "
            f"[{html.escape(s['kind'])}] {html.escape(str(s['summary'])[:180])}</li>"
            for s in c["claude_steps"]
        )

        cards_html.append(f"""
        <section class="task-card">
          <div class="card-head">
            <div>
              <h2>{html.escape(c['title'])}</h2>
              <p class="prompt"><strong>完全相同提示词：</strong>{html.escape(c['prompt'])}</p>
            </div>
            <span class="speed-badge">{html.escape(c['speedup'])}</span>
          </div>
          <div class="metrics-grid">
            <div class="metric folio-box">
              <div class="m-title">Folio 专用 Harness</div>
              <div class="m-stat">
                {c['folio_wall']}s · {c['folio_tools']} tools ·
                {c['folio_in_tok']:,} in_tok · {html.escape(c['folio_check'])}
              </div>
            </div>
            <div class="metric claude-box">
              <div class="m-title">Claude Code 通用 Harness</div>
              <div class="m-stat">
                {c['claude_wall']}s · {c['claude_turns']} turns ·
                {c['claude_in_tok']:,} in_tok · {html.escape(c['claude_check'])}
              </div>
            </div>
          </div>
          {shots_block}
          <div class="replies-grid">
            <div class="reply-col">
              <h3>Folio 真实回复</h3>
              <pre>{html.escape(c['folio_reply'])}</pre>
              <details>
                <summary>查看 Folio 逐毫秒事件延迟（{len(c['folio_steps'])} 步）</summary>
                <ol>{f_tl}</ol>
              </details>
            </div>
            <div class="reply-col">
              <h3>Claude Code 真实回复</h3>
              <pre>{html.escape(c['claude_reply'])}</pre>
              <details>
                <summary>查看 Claude Code 逐轮交互延迟（{len(c['claude_steps'])} 步）</summary>
                <ol>{c_tl}</ol>
              </details>
            </div>
          </div>
        </section>
        """)

    doc_html = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Folio vs Claude Code 同提示词实测与成果截图</title>
  <style>
    :root {{
      color-scheme: dark;
      --bg: #070b14;
      --panel: #0f172a;
      --card: #131c2e;
      --border: #1e293b;
      --text: #f8fafc;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --green: #34d399;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px 20px 64px;
      background: radial-gradient(circle at 20% 8%, #13223b 0%, var(--bg) 55%);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Segoe UI", sans-serif;
    }}
    .wrap {{ max-width: 1240px; margin: 0 auto; }}
    header {{ margin-bottom: 24px; }}
    header h1 {{ margin: 0 0 6px; font-size: 26px; }}
    header p {{ margin: 0; color: var(--muted); font-size: 14px; }}
    .task-card {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 24px;
      margin-bottom: 24px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.35);
    }}
    .card-head {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 16px;
    }}
    .card-head h2 {{ margin: 0 0 8px; font-size: 20px; }}
    .prompt {{
      margin: 0;
      padding: 10px 14px;
      background: #0b1220;
      border-left: 3px solid var(--accent);
      border-radius: 8px;
      font-size: 14px;
      color: #e2e8f0;
    }}
    .speed-badge {{
      padding: 6px 14px;
      border-radius: 999px;
      background: rgba(6, 95, 70, 0.4);
      border: 1px solid #10b981;
      color: #6ee7b7;
      font-weight: 700;
      font-size: 14px;
      white-space: nowrap;
    }}
    .metrics-grid, .shots-grid, .replies-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 16px;
      margin-top: 18px;
    }}
    .metric {{
      padding: 14px 16px;
      border-radius: 12px;
      background: var(--card);
      border: 1px solid var(--border);
    }}
    .folio-box {{ border-color: rgba(56, 189, 248, 0.4); }}
    .m-title {{ font-size: 12px; color: var(--muted); font-weight: 600; }}
    .m-stat {{ margin-top: 6px; font-size: 15px; font-weight: 700; }}
    .shot-col, .reply-col {{
      background: #0b1220;
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 14px;
    }}
    .shot-head {{ font-size: 13px; font-weight: 700; margin-bottom: 10px; }}
    .shot-head.folio {{ color: var(--accent); }}
    .shot-head.claude {{ color: #cbd5e1; }}
    .shot-list img {{
      width: 100%;
      border-radius: 8px;
      border: 1px solid #334155;
      background: #fff;
      display: block;
      margin-bottom: 10px;
    }}
    .reply-col h3 {{ margin: 0 0 8px; font-size: 14px; color: var(--muted); }}
    pre {{
      white-space: pre-wrap;
      word-break: break-word;
      margin: 0 0 10px;
      padding: 12px;
      background: var(--card);
      border-radius: 8px;
      font-family: inherit;
      font-size: 13px;
      line-height: 1.55;
      color: #e2e8f0;
    }}
    details summary {{
      cursor: pointer;
      color: var(--accent);
      font-size: 12px;
      font-weight: 600;
    }}
    details ol {{
      margin: 8px 0 0;
      padding-left: 18px;
      font-size: 12px;
      color: var(--muted);
      line-height: 1.6;
    }}
    @media (max-width: 860px) {{
      .metrics-grid, .shots-grid, .replies-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>Folio vs Claude Code 同提示词真实对比与成果截图</h1>
      <p>
        模型：<code>{html.escape(model_slug)}</code> ·
        Folio 线上工作区：<code>真实演示对比（同提示词版）</code> ({html.escape(folio_url)})
      </p>
    </header>
    {''.join(cards_html)}
  </div>
</body>
</html>
"""
    out_html.write_text(doc_html, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folio-url", default=DEFAULT_FOLIO_URL)
    parser.add_argument("--anthropic-base-url", default=DEFAULT_ANTHROPIC_URL)
    parser.add_argument(
        "--tasks",
        default="all",
        help="Comma-separated keys or 'all' (word_fill..cross_session)",
    )
    parser.add_argument("--out-md", type=Path, default=Path("presentation/live-demo-trace.md"))
    parser.add_argument(
        "--out-html", type=Path, default=Path("presentation/live-demo-showcase.html")
    )
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args()

    cfg = json.loads(Path("data/provider.json").read_text(encoding="utf-8"))
    settings = _check_server(args.folio_url)
    model_slug = settings["model"]
    if not settings.get("configured") or not cfg.get("api_key"):
        raise RuntimeError("Folio /api/settings 未配置有效 API Key，无法启动真实演示")

    selected = (
        ["word_fill", "excel_fill", "doc_edit", "clone_exemplar", "cross_session"]
        if args.tasks.strip().lower() == "all"
        else [t.strip() for t in args.tasks.split(",") if t.strip()]
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for old_png in OUTPUT_DIR.glob("*.png"):
        old_png.unlink(missing_ok=True)

    print(
        f"=== 同提示词端到端对比 & 成果截图 | 服务: {args.folio_url} | 模型: {model_slug} ===",
        flush=True,
    )

    sections: list[str] = [
        "# Folio vs Claude Code 同提示词真实对比与成果截图\n",
        f"- **模型**：`{model_slug}`\n"
        f"- **Folio 服务**：{args.folio_url}（已在界面创建工作区 `真实演示对比（同提示词版）`）\n"
        "- **Claude Code CLI**：本地 `claude -p --effort low --output-format stream-json "
        "--verbose`（发送与 Folio 完全逐字相同的自然语言提示词）\n",
    ]
    summary_rows: list[tuple[str, str, str, str]] = []
    showcase_cards: list[dict] = []

    with (
        httpx.Client(base_url=args.folio_url, timeout=180.0) as client,
        tempfile.TemporaryDirectory() as tmp_dir,
    ):
        tmp_path = Path(tmp_dir)
        render_cache = tmp_path / "render_cache"
        render_cache.mkdir(parents=True, exist_ok=True)

        ws = client.post(
            "/api/workspaces",
            headers={"Origin": args.folio_url},
            json={"name": "真实演示对比（同提示词版）"},
        ).json()["id"]
        base = f"/api/workspaces/{ws}"
        client.post(f"{base}/seed", headers={"Origin": args.folio_url}).raise_for_status()
        docs = client.get(f"{base}/documents").json()
        templates = {Path(d["name"]).suffix: d for d in docs if d["role"] == "template"}
        exemplar_bytes = bm._make_exemplar_docx(tmp_path / "exemplar_tmp.docx")
        exemplar_doc = client.post(
            f"{base}/documents",
            headers={"Origin": args.folio_url},
            data={"role": "template"},
            files={"file": ("项目年度绩效申报简表_范例.docx", exemplar_bytes)},
        ).json()

        task_specs = {
            "word_fill": {
                "title": "1. Word 多源填表",
                "prompt": (
                    "帮我把《软件工程课程设计与大创结题登记表.docx》填完，"
                    "阶段研发总结控制在120字以内，生成新文件别改原件。"
                ),
                "template_id": templates[".docx"]["id"],
                "checker": lambda p: bm._check_docx_fill(p)[1],
                "suffix": ".docx",
            },
            "excel_fill": {
                "title": "2. Excel 多源填表",
                "prompt": (
                    "帮我把《学科竞赛团队报名与学分认定表.xlsx》填好，"
                    "注意别破坏表格里的公式，另存一份新文件。"
                ),
                "template_id": templates[".xlsx"]["id"],
                "checker": lambda p: bm._check_xlsx_fill(p)[1],
                "suffix": ".xlsx",
            },
            "doc_edit": {
                "title": "3. Word 编辑与中文排版",
                "prompt": (
                    "把《大创项目立项与阶段进展报告.docx》里的“文档助手原型”改成"
                    "“Folio 个人文档工作台”，标题改成黑体三号居中加粗，"
                    "正文改成宋体小四、1.5倍行距、首行缩进2字符，另存一份。"
                ),
                "template_id": None,
                "checker": bm._check_docx_edit,
                "suffix": ".docx",
            },
            "clone_exemplar": {
                "title": "4. 范例文档语义克隆",
                "prompt": (
                    "照着《项目年度绩效申报简表_范例.docx》的样子，保留表头和排版，"
                    "把里面的内容换成我们这个大创项目的信息，另存一份。"
                ),
                "template_id": exemplar_doc["id"],
                "checker": bm._check_exemplar,
                "suffix": ".docx",
            },
            "cross_session": {
                "title": "5. 跨会话信息获取",
                "prompt": "把我们大创项目的编号、批准经费和蓝桥杯证书编号发我一下，一句话就行。",
                "template_id": None,
                "checker": lambda _p: "",
                "suffix": "",
            },
        }

        for key in selected:
            spec = task_specs[key]
            prompt = spec["prompt"]
            print(f"\n==================== {spec['title']} ====================", flush=True)
            print(f"双方完全相同提示词: {prompt}", flush=True)

            pre_note = ""
            if key == "cross_session":
                conv1 = client.post(
                    f"{base}/conversations",
                    headers={"Origin": args.folio_url},
                    json={"name": "大创核心指标核对"},
                ).json()["id"]
                print("\n  >> [Folio 前置会话] 先核对项目核心指标留存上下文：", flush=True)
                pre = _run_folio_task(
                    client,
                    args.folio_url,
                    ws,
                    "先帮我把资料里大创项目编号、批准经费和蓝桥杯证书编号核对整理一下。",
                    conversation_id=conv1,
                )
                pre_note = f"（前置会话耗时 {pre['wall_s']}s）"
                conv_id = client.post(
                    f"{base}/conversations",
                    headers={"Origin": args.folio_url},
                    json={"name": "新会话直接提问"},
                ).json()["id"]
            else:
                conv_id = client.post(
                    f"{base}/conversations",
                    headers={"Origin": args.folio_url},
                    json={"name": spec["title"]},
                ).json()["id"]

            print("\n  >> [Folio 实时事件流]", flush=True)
            f_res = _run_folio_task(
                client,
                args.folio_url,
                ws,
                prompt,
                template_id=spec["template_id"],
                conversation_id=conv_id,
            )

            f_pngs: list[Path] = []
            f_check = "no_artifact"
            if key == "cross_session":
                ok3 = all(
                    x in f_res["reply"] for x in ("202611451023", "12000", "LQ2026JS0819")
                )
                f_check = f"matched_3_facts={ok3}"
            elif f_res["artifacts"]:
                art = next(
                    (
                        a
                        for a in reversed(f_res["artifacts"])
                        if a.get("name", "").endswith(spec["suffix"])
                    ),
                    f_res["artifacts"][-1],
                )
                dl_tmp = tmp_path / f"folio_{key}{spec['suffix']}"
                dl_tmp.write_bytes(client.get(art["download_url"]).content)
                f_check = spec["checker"](dl_tmp)
                f_dest = OUTPUT_DIR / f"{key}_folio{spec['suffix']}"
                f_pngs = _save_and_render(
                    dl_tmp, f_dest, render_cache, f"{key}_folio", OUTPUT_DIR
                )

            print(
                f"  >> [Folio 完成] 总耗时={f_res['wall_s']}s | tools={f_res['tool_calls']} "
                f"| llm_calls={f_res['llm_calls']} | in_tok={f_res['in_tokens']} "
                f"| out_tok={f_res['out_tokens']} | 校验={f_check} | 截图={len(f_pngs)}张",
                flush=True,
            )
            print(f"  >> [Folio 真实回复]:\n{f_res['reply']}\n", flush=True)

            with tempfile.TemporaryDirectory() as cdir:
                cpath = Path(cdir)
                bm._seed_dir(cpath)
                if key == "clone_exemplar":
                    bm._make_exemplar_docx(cpath / "项目年度绩效申报简表_范例.docx")
                before_mtimes = {
                    p.name: p.stat().st_mtime_ns for p in cpath.iterdir() if p.is_file()
                }
                print("  >> [Claude Code 实时事件流]", flush=True)
                c_res = _run_claude_stream(
                    prompt,
                    model_slug,
                    cfg["api_key"],
                    args.anthropic_base_url,
                    cpath,
                )
                c_pngs: list[Path] = []
                if key == "cross_session":
                    ok3 = all(
                        x in c_res["reply"] for x in ("202611451023", "12000", "LQ2026JS0819")
                    )
                    c_check = f"matched_3_facts={ok3}"
                else:
                    found_out, in_place = _discover_claude_output(
                        cpath, before_mtimes, spec["suffix"]
                    )
                    if found_out is None:
                        c_check = "missing_output_file"
                    else:
                        c_check = spec["checker"](found_out)
                        if in_place:
                            c_check += " (直接改写了原件)"
                        c_dest = OUTPUT_DIR / f"{key}_claude{spec['suffix']}"
                        c_pngs = _save_and_render(
                            found_out, c_dest, render_cache, f"{key}_claude", OUTPUT_DIR
                        )

                u = c_res["usage"]
                in_tok = (
                    u.get("input_tokens", 0)
                    + u.get("cache_read_input_tokens", 0)
                    + u.get("cache_creation_input_tokens", 0)
                )
                print(
                    f"  >> [Claude 完成] 总耗时={c_res['wall_s']}s | turns={c_res['turns']} "
                    f"| in_tok={in_tok} | out_tok={u.get('output_tokens', 0)} "
                    f"| 校验={c_check} | 截图={len(c_pngs)}张",
                    flush=True,
                )
                print(f"  >> [Claude 真实回复]:\n{c_res['reply']}\n", flush=True)

            speedup = round(c_res["wall_s"] / f_res["wall_s"], 2) if f_res["wall_s"] > 0 else 0
            tok_ratio = (
                round(in_tok / f_res["in_tokens"], 2) if f_res["in_tokens"] > 0 else 0
            )
            speed_label = f"{speedup}× 更快 · {tok_ratio}× 省Token"
            f_col = (
                f"{f_res['wall_s']}s ({f_res['tool_calls']} tools, "
                f"{f_res['llm_calls']} LLM, {f_res['in_tokens']:,} in_tok) · "
                f"{f_check} {pre_note}"
            ).strip()
            summary_rows.append(
                (
                    spec["title"],
                    f_col,
                    f"{c_res['wall_s']}s ({c_res['turns']} turns, {in_tok:,} in_tok) · {c_check}",
                    speed_label,
                )
            )
            showcase_cards.append(
                {
                    "key": key,
                    "title": spec["title"],
                    "prompt": prompt,
                    "speedup": speed_label,
                    "folio_wall": f_res["wall_s"],
                    "folio_tools": f_res["tool_calls"],
                    "folio_llm_calls": f_res["llm_calls"],
                    "folio_in_tok": f_res["in_tokens"],
                    "folio_out_tok": f_res["out_tokens"],
                    "folio_check": f_check,
                    "folio_reply": f_res["reply"],
                    "folio_steps": f_res["steps"],
                    "folio_pngs": f_pngs,
                    "claude_wall": c_res["wall_s"],
                    "claude_turns": c_res["turns"],
                    "claude_in_tok": in_tok,
                    "claude_out_tok": int(u.get("output_tokens") or 0),
                    "claude_check": c_check,
                    "claude_reply": c_res["reply"],
                    "claude_steps": c_res["steps"],
                    "claude_pngs": c_pngs,
                }
            )

            f_timeline = "\n".join(
                f"- `t+{s['t_s']:.2f}s (+{s['delta_s']:.2f}s)` `[{s['kind']}]` {s['summary']}"
                for s in f_res["steps"]
            )
            c_timeline = "\n".join(
                f"- `t+{s['t_s']:.2f}s (+{s['delta_s']:.2f}s)` `[{s['kind']}]` "
                + str(s["summary"]).replace("\n", " ")[:240]
                for s in c_res["steps"]
            )
            f_quote = f_res["reply"].replace("\n", "\n> ")
            c_quote = c_res["reply"].replace("\n", "\n> ")
            shot_md = ""
            if f_pngs or c_pngs:
                f_links = "、".join(f"`{p}`" for p in f_pngs) or "无"
                c_links = "、".join(f"`{p}`" for p in c_pngs) or "无"
                shot_md = f"\n**成果截图**：Folio {f_links} ｜ Claude Code {c_links}\n"

            sections.append(
                f"## {spec['title']}\n\n"
                f"**双方完全相同提示词**：{prompt}\n"
                f"{shot_md}\n"
                f"### Folio 专用 Harness（总耗时 `{f_res['wall_s']}s` · `{f_check}`）\n"
                f"{f_timeline}\n\n"
                f"**Folio 真实完整回复**：\n\n> {f_quote}\n\n"
                f"### Claude Code 通用 Harness（总耗时 `{c_res['wall_s']}s` · "
                f"`{c_res['turns']} turns` · `{in_tok:,} in_tok` · `{c_check}`）\n"
                f"{c_timeline}\n\n"
                f"**Claude Code 真实回复**：\n\n> {c_quote}\n\n---\n"
            )

    summary_md = [
        "\n## 汇总对比\n",
        "| 任务 | Folio 专用 Harness | Claude Code 通用 Harness | 速度对比 |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for title, fcol, ccol, sp in summary_rows:
        summary_md.append(f"| {title} | {fcol} | {ccol} | **{sp}** |")

    content = "\n".join(sections[:2] + summary_md + ["\n"] + sections[2:])
    args.out_md.write_text(content, encoding="utf-8")
    _render_showcase_html(args.out_html, model_slug, args.folio_url, showcase_cards)
    if args.out_json:
        json_rows = [
            {
                k: v
                for k, v in card.items()
                if k not in {"folio_steps", "claude_steps", "folio_pngs", "claude_pngs"}
            }
            for card in showcase_cards
        ]
        args.out_json.write_text(
            json.dumps({"model": model_slug, "tasks": json_rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    print(f"已写入 Trace: {args.out_md} 与成果对比页: {args.out_html}", flush=True)


if __name__ == "__main__":
    main()
