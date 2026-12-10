"""End-to-end course design acceptance verification script.

Covers all three required modules + async classification + accuracy & latency metrics:
1. Async intelligent document classification & data-type recognition (/classify)
2. Multi-source Word & Excel template filling (/tasks -> fill_template) + accuracy check
3. Custom formatted summary table generation (/tasks -> generate_table)
4. Unstructured entity extraction & SQLite persistence (/tasks -> save_extraction)
5. Natural-language document editing & Chinese typography formatting (/tasks -> edit_document)
"""

import argparse
import io
import json
import re
import time
from decimal import Decimal
from pathlib import Path

import httpx
from docx import Document
from docx.oxml.ns import qn
from docx.text.run import Run
from openpyxl import load_workbook

from folio.documents.docx_read import target_text, word_targets

EXPECTED_DOCX_VALUES = {
    "paragraph:1": "软件工程学院",
    "table:0/row:0/cell:1": "文档理解",
    "table:0/row:0/cell:3": "202611451023",
    "table:0/row:1/cell:1": "省级",
    "table:0/row:1/cell:3": "陈明远",
    "table:0/row:2/cell:1": "高焱",
    "table:0/row:2/cell:3": "2306010123",
    "table:0/row:3/cell:1": "13851902301",
    "table:0/row:3/cell:3": "gaoyan23@jit.edu.cn",
    "table:0/row:4/cell:1": "蒋徐杰（学号 2306010124）",
    "table:0/row:4/cell:3": "A406",
    "table:0/row:5/cell:1": "12000",
    "table:0/row:5/cell:3": "7800",
    "table:0/row:6/cell:1": "蓝桥杯",
}
DOCX_NUMBERS = {"table:0/row:5/cell:1", "table:0/row:5/cell:3"}
DOCX_FRAGMENTS = {"paragraph:1", "table:0/row:0/cell:1", "table:0/row:6/cell:1"}
DOCX_ALTERNATIVES = {
    "table:0/row:1/cell:1": ("省级", "省级大学生创新创业训练计划项目"),
    "table:0/row:1/cell:3": ("陈明远", "陈明远副教授"),
    "table:0/row:4/cell:3": ("A406", "江宁校区科技楼 A406"),
}
DOCX_COMPONENTS = {"table:0/row:4/cell:1": ("蒋徐杰", "2306010124")}
EXPECTED_EXTRACTIONS = {
    "项目名称": ("text", "基于大语言模型的校园文档理解与多源数据融合系统"),
    "项目编号": ("identifier", "202611451023"),
    "批准经费": ("number", "12000"),
    "负责人学号": ("identifier", "2306010123"),
    "联系电话": ("contact", "13851902301"),
    "蓝桥杯证书编号": ("identifier", "LQ2026JS0819"),
}
_NUMBER = re.compile(r"[-+]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?(?:[eE][-+]?\d+)?")


def wait_task(
    client: httpx.Client, base: str, task_id: str, timeout: int = 120, *, approved_targets=(),
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"{base}/tasks/{task_id}")
        resp.raise_for_status()
        task = resp.json()
        if pending := task.get("file_confirmation"):
            allowed = {file["id"] for file in pending["files"]} <= set(approved_targets)
            reply = client.post(f"{base}/tasks/{task_id}/file-confirmation", json={
                "id": pending["id"], "approved": allowed,
            })
            if reply.status_code != 409:
                reply.raise_for_status()
            require(allowed, "Agent 请求写入验收任务未指定的文件")
        if task["status"] in {"completed", "failed", "interrupted", "cancelled", "recovery_failed"}:
            return task
        time.sleep(0.8)
    raise TimeoutError(f"任务 {task_id} 超时")


class AcceptanceFailure(RuntimeError):
    """A required acceptance criterion was not met."""


def require(condition, message):
    if not condition:
        raise AcceptanceFailure(message)


def response_json(response):
    response.raise_for_status()
    return response.json()


def completed_task(
    client, base, label, instruction, max_seconds, template_id=None, *, edit_document_id=None,
):
    started = time.monotonic()
    submitted = response_json(
        client.post(
            base + "/tasks",
            json={
                "instruction": instruction,
                "template_id": template_id,
                "clear_template": not template_id,
            },
        )
    )
    task = wait_task(
        client, base, submitted["id"], timeout=max_seconds + 30,
        approved_targets=[key for key in (template_id, edit_document_id) if key],
    )
    elapsed = time.monotonic() - started
    require(task["status"] == "completed", f"{label}失败：状态 {task['status']}")
    require(task.get("artifacts"), f"{label}未生成文件")
    require(elapsed <= max_seconds, f"{label}耗时 {elapsed:.2f}s，超过 {max_seconds}s")
    print(f"{label}：完成，耗时 {elapsed:.2f}s")
    return task


def artifact_of(task, kind, suffix):
    artifacts = [
        item
        for item in task["artifacts"]
        if item.get("report", {}).get("kind") == kind and item["name"].endswith(suffix)
    ]
    require(artifacts, f"未生成要求的 {kind} / {suffix} 文件")
    return artifacts[-1]


def download(client, artifact, out_dir):
    response = client.get(artifact["download_url"])
    response.raise_for_status()
    raw = response.content
    require(raw, f"下载文件为空：{artifact['name']}")
    name = Path(artifact["name"]).name
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{artifact['id']}-{name}").write_bytes(raw)
    return raw


def matches_value(actual, expected, *, numeric=False, fragment=False):
    text = str(actual).strip()
    expected = str(expected).strip()
    if numeric:
        return (
            bool(_NUMBER.fullmatch(text))
            and bool(_NUMBER.fullmatch(expected))
            and (Decimal(text.replace(",", "")) == Decimal(expected.replace(",", "")))
        )
    return expected in text if fragment else text == expected


def contains_component(text, value):
    return bool(re.search(r"(?<![A-Za-z0-9])" + re.escape(value) + r"(?![A-Za-z0-9])", text))


def check_accuracy(
    blocks,
    expected,
    label,
    minimum,
    *,
    numbers=(),
    fragments=(),
    alternatives=None,
    components=None,
):
    actual = {item["address"]: item["text"] for item in blocks}
    matched = 0
    for address, value in expected.items():
        text = str(actual.get(address, ""))
        if address in (components or {}):
            match = all(contains_component(text, part) for part in components[address])
        elif address in (alternatives or {}):
            match = any(matches_value(text, option) for option in alternatives[address])
        else:
            match = matches_value(
                text, value, numeric=address in numbers, fragment=address in fragments
            )
        matched += match
    accuracy = matched / len(expected)
    print(f"{label}准确率：{accuracy:.1%} ({matched}/{len(expected)})")
    require(accuracy >= minimum, f"{label}准确率低于 {minimum:.0%}")


def check_extractions(client, base, task, artifact, report):
    records = [
        row
        for row in response_json(client.get(base + "/extractions"))
        if row["task_id"] == task["id"]
    ]
    fields = report.get("fields", [])
    require(len(records) == len(fields) == len(EXPECTED_EXTRACTIONS), "提取字段数量不完整或重复")
    require({row["field_name"] for row in records} == set(EXPECTED_EXTRACTIONS), "提取字段名称不符")
    require(
        {field["address"] for field in fields} == set(EXPECTED_EXTRACTIONS), "提取报告字段名称不符"
    )
    by_field = {field["address"]: field for field in fields}
    sources = {
        doc["id"]
        for doc in response_json(client.get(base + "/documents"))
        if doc["role"] == "source"
    }
    for row in records:
        label = row["field_name"]
        dtype, expected = EXPECTED_EXTRACTIONS[label]
        field = by_field[label]
        require(row["data_type"] == field.get("data_type") == dtype, f"提取字段类型错误：{label}")
        require(
            matches_value(row["field_value"], expected, numeric=dtype == "number")
            and matches_value(field["value"], expected, numeric=dtype == "number"),
            f"提取字段值错误：{label}",
        )
        require(
            row["artifact_id"] == artifact["id"] and row["document_id"] in sources,
            f"提取字段来源不符：{label}",
        )
        citation = {key: row[key] for key in ("document_id", "address", "quote")}
        require(
            any(
                all(source.get(key) == value for key, value in citation.items())
                for source in field.get("sources", [])
            ),
            f"提取报告与台账引用不一致：{label}",
        )
        page = response_json(
            client.get(
                base + "/documents/" + row["document_id"],
                params={"address": row["address"], "limit": 1},
            )
        )
        require(
            row["quote"]
            and any(
                block["address"] == row["address"] and row["quote"] in block["text"]
                for block in page["blocks"]
            ),
            f"提取原文引用不可核验：{label}",
        )
        require(contains_component(row["quote"], expected), f"提取字段值没有对应引用：{label}")


def _style_chain(style):
    seen = set()
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        yield style.element
        style = style.base_style


def _effective(nodes, tag, attribute="val"):
    for node in nodes:
        if node is None:
            continue
        child = node.find(qn("w:" + tag))
        if child is not None and tag == "b":
            return child.get(qn("w:" + attribute), "1")
        if child is not None and child.get(qn("w:" + attribute)) is not None:
            return child.get(qn("w:" + attribute))
    return None


def check_word_format(doc):
    defaults = doc.styles.element
    default_rpr = defaults.find(
        "./" + qn("w:docDefaults") + "/" + qn("w:rPrDefault") + "/" + qn("w:rPr")
    )
    default_ppr = defaults.find(
        "./" + qn("w:docDefaults") + "/" + qn("w:pPrDefault") + "/" + qn("w:pPr")
    )
    paragraphs = [(0, doc.paragraphs[0])] + [
        (index, p)
        for index, p in enumerate(doc.paragraphs[1:], 1)
        if p.text.strip() and not p.style.name.lower().startswith("heading")
    ]
    require(len(paragraphs) > 1, "编辑后的正文段落缺失")
    for index, paragraph in paragraphs:
        styles = list(_style_chain(paragraph.style))
        ppr = [paragraph._p.pPr, *(style.find(qn("w:pPr")) for style in styles), default_ppr]
        if index == 0:
            require(_effective(ppr, "jc") == "center", "主标题未居中")
        else:
            require(
                _effective(ppr, "spacing", "line") == "360"
                and _effective(ppr, "spacing", "lineRule") in {None, "auto"},
                f"正文第 {index + 1} 段不是 1.5 倍行距",
            )
            chars = _effective(ppr, "ind", "firstLineChars")
            indent = _effective(ppr, "ind", "firstLine")
            require(
                (chars == "200" if chars is not None else indent == "480")
                and _effective(ppr, "ind", "hanging") in {None, "0"}
                and _effective(ppr, "ind", "hangingChars") in {None, "0"},
                f"正文第 {index + 1} 段不是首行缩进 2 字符",
            )
        for element in paragraph._p.xpath(".//w:r"):
            run = Run(element, paragraph)
            if not run.text.strip():
                continue
            rpr = [
                run._r.rPr,
                *(style.find(qn("w:rPr")) for style in _style_chain(run.style)),
                *(style.find(qn("w:rPr")) for style in styles),
                default_rpr,
            ]
            font = "黑体" if index == 0 else "宋体"
            channels = {"eastAsia"} if re.search(r"[\u2e80-\u9fff]", run.text) else set()
            if re.search(r"[\x21-\x7e]", run.text) or not channels:
                channels.add("ascii")
            require(
                all(_effective(rpr, "rFonts", channel) == font for channel in channels),
                f"第 {index + 1} 段有效字体不是{font}",
            )
            require(
                _effective(rpr, "sz") == ("32" if index == 0 else "24"),
                f"第 {index + 1} 段有效字号不符",
            )
            if index == 0:
                require(_effective(rpr, "b") in {"1", "true", "on"}, "主标题未全部加粗")


def prepare_workspace(client, max_seconds):
    health = response_json(client.get("/health"))
    require(health.get("model_configured"), "请先在设置页配置模型服务和 API Key")
    ws = response_json(client.post("/api/workspaces", json={"name": "课设全流程自动验收空间"}))[
        "id"
    ]
    base = f"/api/workspaces/{ws}"
    seeded = response_json(client.post(base + "/seed"))
    require(
        seeded.get("added_sources") == 4 and seeded.get("added_templates") == 2,
        "校园样本导入不完整",
    )
    docs = response_json(client.get(base + "/documents"))
    memories = response_json(client.get(base + "/memories"))
    memory_documents = {memory["document_id"] for memory in memories}
    candidates = {doc["id"] for doc in docs if doc["id"] not in memory_documents}
    templates = {Path(item["name"]).suffix: item for item in docs if item["role"] == "template"}
    require({".docx", ".xlsx"} <= templates.keys(), "缺少 Word / Excel 待填表格")
    report_docx = next((d for d in docs if d["name"].endswith("进展报告.docx")), None)
    require(report_docx, "缺少文档编辑样本")

    started = time.monotonic()
    job = response_json(client.post(base + "/classify", json={"document_ids": sorted(candidates)}))
    while time.monotonic() - started <= max_seconds:
        classified = response_json(client.get(f"{base}/classify/{job['id']}"))
        if classified["status"] not in {"queued", "running"}:
            break
        time.sleep(0.4)
    else:
        raise AcceptanceFailure("分类超时")
    require(classified["status"] == "completed", "分类失败")
    items = classified.get("items", [])
    require(candidates == {item["document_id"] for item in items}, "分类结果不完整")
    require(
        all(item.get("recognition_source") == "语义识别" for item in items),
        "分类未完成语义识别，已发生结构识别降级",
    )
    return base, templates, report_docx


def run_acceptance(client, out_dir, *, max_seconds=90, min_accuracy=0.8):
    base, templates, report_docx = prepare_workspace(client, max_seconds)

    # Validate preview and downloaded file separately: metadata alone cannot prove a write.
    fill = completed_task(
        client,
        base,
        "Word 多源填表",
        f"根据全部校园资料填写《{templates['.docx']['name']}》，阶段研发总结控制在120字以内。",
        max_seconds,
        templates[".docx"]["id"],
    )
    artifact = artifact_of(fill, "template_fill", ".docx")
    preview = response_json(client.get(f"{base}/artifacts/{artifact['id']}?limit=100"))
    check_accuracy(
        preview["blocks"],
        EXPECTED_DOCX_VALUES,
        "Word 预览",
        min_accuracy,
        numbers=DOCX_NUMBERS,
        fragments=DOCX_FRAGMENTS,
        alternatives=DOCX_ALTERNATIVES,
        components=DOCX_COMPONENTS,
    )
    doc = Document(io.BytesIO(download(client, artifact, out_dir)))
    blocks = [
        {"address": address, "text": target_text(target)} for address, target in word_targets(doc)
    ]
    check_accuracy(
        blocks,
        EXPECTED_DOCX_VALUES,
        "Word 下载",
        min_accuracy,
        numbers=DOCX_NUMBERS,
        fragments=DOCX_FRAGMENTS,
        alternatives=DOCX_ALTERNATIVES,
        components=DOCX_COMPONENTS,
    )

    fill_xlsx = completed_task(
        client,
        base,
        "Excel 多源填表",
        f"根据全部校园资料填写《{templates['.xlsx']['name']}》，保持表格公式。",
        max_seconds,
        templates[".xlsx"]["id"],
    )
    artifact = artifact_of(fill_xlsx, "template_fill", ".xlsx")
    book = load_workbook(io.BytesIO(download(client, artifact, out_dir)))
    try:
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
        check_accuracy(
            [{"address": addr, "text": str(sheet[addr].value)} for addr in expected],
            expected,
            "Excel 下载",
            min_accuracy,
            numbers={"E6", "E7"},
        )
        require(sheet["E8"].value == "=AVERAGE(E6:E7)", "Excel 原公式被破坏")
    finally:
        book.close()

    extraction = completed_task(
        client,
        base,
        "非结构化提取入库",
        "从资料中提取大创项目的项目名称、项目编号、批准经费、负责人学号、"
        "联系电话及蓝桥杯证书编号并保存入库。字段名使用上述名称；"
        "项目名称为text，批准经费为number，联系电话为contact，其余为identifier。",
        max_seconds,
    )
    artifact = artifact_of(extraction, "extraction", ".json")
    check_extractions(
        client, base, extraction, artifact, json.loads(download(client, artifact, out_dir))
    )

    summary = completed_task(
        client,
        base,
        "无模板汇总制表",
        "从课程成绩资料生成一份 Excel 汇总表，列为姓名、学号、JavaEE成绩，"
        "列出高焱和蒋徐杰两人，成绩保持数值类型，不使用现有待填表格。",
        max_seconds,
    )
    artifact = artifact_of(summary, "generated_table", ".xlsx")
    book = load_workbook(io.BytesIO(download(client, artifact, out_dir)))
    try:
        rows = list(book.active.iter_rows(values_only=True))
        require(
            any(tuple(row[:3]) == ("姓名", "学号", "JavaEE成绩") for row in rows),
            "汇总表表头不符合要求",
        )
        for name, number, score in [("高焱", "2306010123", 94), ("蒋徐杰", "2306010124", 95)]:
            require(
                any(
                    len(row) >= 3 and row[0] == name and str(row[1]) == number and row[2] == score
                    for row in rows
                ),
                "汇总表数据或数值类型错误",
            )
    finally:
        book.close()

    edited = completed_task(
        client,
        base,
        "文档编辑排版",
        f"将《{report_docx['name']}》中的“文档助手原型”替换为“Folio 个人文档工作台”，"
        "主标题设为黑体三号居中加粗，正文设为宋体小四、1.5倍行距、首行缩进2字符。",
        max_seconds,
        edit_document_id=report_docx["id"],
    )
    artifact = artifact_of(edited, "document_edit", ".docx")
    require(artifact["report"].get("operations"), "编辑没有报告任何操作")
    doc = Document(io.BytesIO(download(client, artifact, out_dir)))
    text = "\n".join(paragraph.text for paragraph in doc.paragraphs)
    require("Folio 个人文档工作台" in text and "文档助手原型" not in text, "编辑后的正文替换失败")
    check_word_format(doc)
    print(f"验收通过，生成文件已保存至 {out_dir.resolve()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--max-seconds", type=int, default=90)
    parser.add_argument("--min-accuracy", type=float, default=0.8)
    parser.add_argument("--output", type=Path, default=Path("data/acceptance-outputs"))
    args = parser.parse_args()
    if args.max_seconds <= 0 or not 0 < args.min_accuracy <= 1:
        parser.error("耗时上限须大于 0，准确率须在 (0, 1] 内")
    try:
        with httpx.Client(base_url=args.url, timeout=30) as client:
            run_acceptance(
                client, args.output, max_seconds=args.max_seconds, min_accuracy=args.min_accuracy
            )
    except (AcceptanceFailure, httpx.HTTPError, TimeoutError, ValueError, KeyError) as exc:
        raise SystemExit(f"验收失败：{exc}") from exc


if __name__ == "__main__":
    main()
