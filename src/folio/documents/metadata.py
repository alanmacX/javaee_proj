import math
import re
from datetime import datetime
from pathlib import Path

_DATE_PREFIX_RE = re.compile(
    r"^\s*(\d{4})\s*[/年.\-]\s*(\d{1,2})\s*[/月.\-]\s*(\d{1,2})(?:\s*日)?(.*)$"
)


def _normalize_date_str(value: str) -> str:
    match = _DATE_PREFIX_RE.match(value)
    if not match:
        return value
    year, month, day, rest = match.groups()
    iso_date = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    tail = rest.strip()
    return f"{iso_date} {tail}" if tail else iso_date


def scalar_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "text"


def typed_value(value, kind, address):
    if kind == "date":
        try:
            raw = _normalize_date_str(value) if isinstance(value, str) else value
            date_value = datetime.fromisoformat(raw)
            if date_value.tzinfo is not None:
                raise ValueError("Excel 日期不支持时区")
            return date_value
        except (TypeError, ValueError) as exc:
            raise ValueError(f"日期须用 ISO 格式：{address}") from exc
    if kind == "number":
        if isinstance(value, str):
            cleaned = value.strip().replace(",", "")
            if cleaned:
                try:
                    coerced = float(cleaned) if any(c in cleaned for c in ".eE") else int(cleaned)
                except ValueError:
                    coerced = None
                if coerced is not None and math.isfinite(coerced):
                    value = coerced
        if type(value) not in (int, float):
            raise ValueError(f"该位置须填写数值：{address}")
    if kind == "boolean" and type(value) is not bool:
        raise ValueError(f"该位置须填写布尔值：{address}")
    if kind in {"text", "contact", "identifier"}:
        if type(value) in (int, float):
            try:
                if math.isfinite(value):
                    value = str(value)
            except OverflowError as exc:
                raise ValueError(f"数值超出范围：{address}") from exc
        if not isinstance(value, str):
            raise ValueError(f"该位置须填写文本：{address}")
    if type(value) in (int, float):
        try:
            if not math.isfinite(value):
                raise ValueError(f"数值无效：{address}")
        except OverflowError as exc:
            raise ValueError(f"数值超出范围：{address}") from exc
    return value


def structural_metadata(name: str, role: str, blocks: list[dict]) -> dict:
    suffix = Path(name).suffix.lower()
    addresses = [block["address"] for block in blocks]
    if suffix == ".xlsx":
        sheet_count = len({address.rpartition("!")[0] for address in addresses})
        label = "Excel 工作簿"
        summary = f"{label} · {sheet_count} 张有内容的工作表 · {len(blocks)} 个内容块"
        types = ["表格结构"]
    elif suffix == ".docx":
        paragraphs = sum(address.startswith("paragraph:") for address in addresses)
        tables = len(
            {address.split("/", 1)[0] for address in addresses if address.startswith("table:")}
        )
        label = "Word 文档"
        summary = f"{label} · {paragraphs} 段正文 · {tables} 张表格"
        types = (["段落文本"] if paragraphs else []) + (["表格结构"] if tables else [])
    elif suffix == ".pdf":
        page_count = len({address.partition("/")[0] for address in addresses})
        label = "PDF 文档"
        summary = f"{label} · {page_count} 页含可检索文本 · {len(blocks)} 个内容块"
        types = ["页面文本"] if blocks else []
    elif suffix == ".md":
        headings = sum(address.startswith("heading:") for address in addresses)
        tables = len(
            {address.split("/", 1)[0] for address in addresses if address.startswith("table:")}
        )
        lines = len({a.partition("/")[0] for a in addresses if a.startswith("line:")})
        label = "Markdown 文档"
        summary = f"{label} · {headings} 个标题 · {tables} 张表格 · {lines} 行正文"
        types = (
            (["标题结构"] if headings else [])
            + (["表格结构"] if tables else [])
            + (["段落文本"] if lines else [])
        ) or ["基础文本"]
    elif suffix in {".png", ".jpg", ".jpeg"}:
        label = "图片文件"
        preview = blocks[0]["text"][:60] if blocks and blocks[0].get("text") else ""
        summary = f"{label} · {preview}" if preview else label
        types = ["图像内容"]
    else:
        label = "纯文本文档"
        lines = len({a.partition("/")[0] for a in addresses})
        summary = f"{label} · {lines} 行文本"
        types = ["基础文本"]
    return {
        "doc_type": f"{label}模板" if role == "template" else label,
        "data_types": types,
        "summary": summary,
    }
