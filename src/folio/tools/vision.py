"""Multimodal vision reading for uploaded images and scanned PDF/Office pages."""

import base64
from pathlib import Path

from langchain_core.messages import HumanMessage

from folio.documents.image_read import IMAGE_FORMATS
from folio.documents.render import RENDER_FORMATS, render_document_pages

_DEFAULT_VISION_PROMPT = (
    "请准确提取此页面中的所有文字、表格结构、印章及关键字段信息，保留原貌不要编造。"
)


def vision_read_file(
    model,
    path: Path,
    cache_root: Path,
    *,
    page: int = 1,
    prompt: str = "",
) -> dict:
    """Inspect an image file or rendered PDF/Office page using a Vision-capable chat model."""
    if model is None:
        raise ValueError("当前任务未配置支持视觉理解的模型")
    suffix = path.suffix.lower()
    if suffix in IMAGE_FORMATS:
        if page != 1:
            raise ValueError("图片文件仅包含第 1 页")
        target_img = path
        mime = "image/png" if suffix == ".png" else "image/jpeg"
    elif suffix in RENDER_FORMATS:
        pages = render_document_pages(path, cache_root, dpi=150, max_pages=max(20, page))
        if not 1 <= page <= len(pages):
            raise ValueError(f"视觉读取页码超出范围：{page}（共 {len(pages)} 页）")
        target_img = pages[page - 1]
        mime = "image/png"
    else:
        raise ValueError(f"当前格式不支持视觉读取：{path.name}")

    encoded = base64.b64encode(target_img.read_bytes()).decode("ascii")
    message = HumanMessage(
        content=[
            {"type": "text", "text": prompt.strip() or _DEFAULT_VISION_PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
        ]
    )
    response = model.invoke([message])
    text = getattr(response, "text", None)
    if not text:
        content = getattr(response, "content", "")
        text = content if isinstance(content, str) else str(content)
    return {"page": page, "source": path.name, "vision_text": text}
