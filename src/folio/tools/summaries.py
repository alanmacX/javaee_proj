import re

from folio.tools.models import RowBatch
from folio.tools.read import clamp_read_limit

_PARAGRAPH = re.compile(r"paragraph:(\d+)")
_LINE = re.compile(r"line:(\d+)/offset:\d+")


def _range(first: int, last: int, unit: str) -> str:
    numbers = str(first) if first == last else f"{first}–{last}"
    return f"第 {numbers} {unit}"


def read_request_summary(store, workspace, document_id, kind, offset, limit):
    table = "artifacts" if kind == "artifact" else "documents"
    with store.connect() as conn:
        resource = conn.execute(
            f"SELECT name FROM {table} WHERE workspace=? AND id=?",
            (workspace, document_id),
        ).fetchone()
    name = resource["name"] if resource else ("生成文件" if kind == "artifact" else "文档")
    if offset < 0:
        return name
    return f"{name} · 请求{_range(offset + 1, offset + clamp_read_limit(limit), '个内容块')}"


def read_result_summary(result):
    name, blocks, offset = result["name"], result["blocks"], result["offset"]
    if not blocks:
        return f"{name} · 此范围无内容"
    for pattern, unit in ((_PARAGRAPH, "段"), (_LINE, "行")):
        matches = [pattern.fullmatch(block["address"]) for block in blocks]
        if all(matches):
            start, end = int(matches[0][1]) + 1, int(matches[-1][1]) + 1
            return f"{name} · {_range(start, end, unit)}"
    return f"{name} · {_range(offset + 1, offset + len(blocks), '个内容块')}"


def fill_summary(patch_count: int, batches: list[RowBatch], image_count: int = 0) -> str:
    parts = []
    for batch in batches[:3]:
        count = (
            batch.source.end_row - batch.source.start_row + 1 if batch.source else len(batch.rows)
        )
        if batch.sheet is None:
            target, first = f"第 {batch.table + 1} 个表格", batch.start_row + 1
        else:
            target, first = f"工作表「{batch.sheet}」", batch.start_row
        parts.append(f"{target} {_range(first, first + count - 1, '行')}")
    if len(batches) > 3:
        parts.append(f"另 {len(batches) - 3} 批")
    if patch_count:
        parts.append(f"填写 {patch_count} 处")
    if image_count:
        parts.append(f"插图 {image_count} 张")
    return " · ".join(parts)
