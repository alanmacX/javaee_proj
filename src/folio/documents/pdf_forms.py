"""Native PDF AcroForm field inspection and filling via pypdf."""

from pathlib import Path

from pypdf import PdfReader, PdfWriter


def read_pdf_form_fields(path: Path) -> list[dict]:
    """Return a compact list of AcroForm fields in a PDF, or [] if none exist."""
    reader = PdfReader(path)
    if reader.is_encrypted:
        return []
    fields = reader.get_fields() or {}
    result: list[dict] = []
    for name, meta in list(fields.items())[:200]:
        ft = str(meta.get("/FT") or "")
        val = meta.get("/V")
        opts = meta.get("/Opt")
        entry = {
            "name": str(name),
            "type": ft.lstrip("/") or "text",
            "value": "" if val is None else str(val),
        }
        if opts:
            entry["options"] = [str(o) for o in opts[:30]]
        result.append(entry)
    return result


def fill_pdf_form(source: Path, output: Path, values: dict[str, str]) -> list[str]:
    """Fill existing AcroForm fields on a PDF copy and verify written values on read-back."""
    if not values:
        raise ValueError("请提供至少一个 PDF 表单字段值")
    reader = PdfReader(source)
    if reader.is_encrypted:
        raise ValueError("请先移除 PDF 密码保护再填写表单")
    if not reader.pages:
        raise ValueError("PDF 文件不包含有效页面")
    existing = reader.get_fields() or {}
    if not existing:
        raise ValueError("该 PDF 不包含可填写的 AcroForm 表单域")
    unknown = sorted(set(values) - set(existing))
    if unknown:
        raise ValueError(f"PDF 表单不存在以下字段：{', '.join(unknown[:10])}")

    writer = PdfWriter()
    writer.append(reader)
    str_values = {str(k): str(v) for k, v in values.items()}
    for page in writer.pages:
        writer.update_page_form_field_values(page, str_values, auto_regenerate=False)

    with output.open("wb") as handle:
        writer.write(handle)

    verified = PdfReader(output)
    after = verified.get_fields() or {}
    for key, expected in str_values.items():
        actual = after.get(key, {}).get("/V")
        if str(actual or "") != expected:
            raise ValueError(f"PDF 表单回读校验失败：{key}")
    return [f"填写 PDF 表单字段 {len(str_values)} 项：{', '.join(list(str_values)[:5])}"]
