from pathlib import Path


def scalar_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return "text"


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
