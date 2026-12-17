import base64
import io
import logging
import re
from pathlib import Path
from time import perf_counter
from typing import BinaryIO, Literal

from folio.documents.annotations import export_annotated_copy
from folio.documents.render import RENDER_FORMATS, render_available, render_document_pages
from folio.errors import NotFoundError
from folio.store import Store, uid
from folio.tools import DocumentTools

logger = logging.getLogger(__name__)
_EXPORT_FILE_RE = re.compile(r"^[0-9a-f]{32}\.(?:pdf|docx|xlsx|md|txt)$")
_IMAGE_FORMATS = frozenset({".png", ".jpg", ".jpeg"})


def upload_document(
    store: Store, workspace: str, name: str, role: str, content: bytes | BinaryIO,
    operation_id: str | None = None,
    *, size: int | None = None,
):
    started_at = perf_counter()
    logger.info(
        "Upload parse started workspace=%s file=%r role=%s bytes=%d",
        workspace,
        name,
        role,
        len(content) if isinstance(content, bytes) else size,
    )
    try:
        document = store.add_document(workspace, name, role, content, operation_id=operation_id)
    except Exception as exc:
        logger.warning(
            "Upload parse failed workspace=%s error_type=%s duration_ms=%.1f",
            workspace,
            type(exc).__name__,
            (perf_counter() - started_at) * 1000,
        )
        if isinstance(exc, (NotFoundError, ValueError)):
            raise
        raise ValueError("无法解析该文件，请确认文件未损坏且未加密") from exc
    logger.info(
        "Upload parse completed workspace=%s file=%r document_id=%s blocks=%d duration_ms=%.1f",
        workspace,
        name,
        document["id"],
        document["block_count"],
        (perf_counter() - started_at) * 1000,
    )
    return document


def read_document_page(
    store: Store, workspace: str, document_id: str, offset: int, limit: int, address: str | None
):
    if address:
        blocks = store.document(workspace, document_id)["blocks"]
        offset = next((i for i, b in enumerate(blocks) if b["address"] == address), offset)
    if offset < 0:
        raise ValueError("offset 须大于或等于 0")
    limit = max(1, min(100, limit))
    return DocumentTools(store, workspace, "").read(document_id, offset, limit)


def list_session_document_groups(store: Store, workspace: str) -> dict:
    return store.session_document_groups(workspace)


def set_document_role(store: Store, workspace: str, document_id: str, role: str) -> dict:
    return store.update_document_role(workspace, document_id, role)


def _target_file(
    store: Store, workspace: str, kind: Literal["document", "artifact"], target_id: str
):
    if kind == "artifact":
        item = store.artifact(workspace, target_id)
        return Path(item["path"]), item["name"]
    item = store.document(workspace, target_id, with_blocks=False)
    if item["role"] == "archived":
        raise NotFoundError("未找到该文档")
    return Path(item["path"]), item["name"]


def render_target_pages(
    store: Store,
    workspace: str,
    kind: Literal["document", "artifact"],
    target_id: str,
    *,
    dpi: int = 150,
    max_pages: int = 20,
) -> dict:
    path, name = _target_file(store, workspace, kind, target_id)
    suffix = path.suffix.lower()
    prefix = "artifacts" if kind == "artifact" else "documents"
    if suffix in _IMAGE_FORMATS:
        return {
            "supported": True,
            "name": name,
            "page_count": 1,
            "pages": [
                {
                    "page": 1,
                    "url": f"/api/workspaces/{workspace}/{prefix}/{target_id}/pages/1",
                }
            ],
            "availability": render_available(),
        }
    if suffix not in RENDER_FORMATS:
        return {
            "supported": False,
            "page_count": 0,
            "pages": [],
            "availability": render_available(),
        }
    pages = render_document_pages(
        path, store.root / workspace / "render_cache", dpi=dpi, max_pages=max_pages
    )
    return {
        "supported": True,
        "name": name,
        "page_count": len(pages),
        "pages": [
            {
                "page": idx,
                "url": f"/api/workspaces/{workspace}/{prefix}/{target_id}/pages/{idx}",
            }
            for idx in range(1, len(pages) + 1)
        ],
        "availability": render_available(),
    }


def render_target_page_file(
    store: Store,
    workspace: str,
    kind: Literal["document", "artifact"],
    target_id: str,
    page: int,
    *,
    dpi: int = 150,
    max_pages: int = 20,
) -> Path:
    if page < 1:
        raise ValueError("页码须大于或等于 1")
    path, _ = _target_file(store, workspace, kind, target_id)
    if path.suffix.lower() in _IMAGE_FORMATS:
        if page != 1:
            raise NotFoundError("未找到该页面图像")
        return path
    pages = render_document_pages(
        path, store.root / workspace / "render_cache", dpi=dpi, max_pages=max_pages
    )
    if page > len(pages):
        raise NotFoundError("未找到该页面图像")
    return pages[page - 1]


def export_target_annotations(
    store: Store,
    workspace: str,
    kind: Literal["document", "artifact"],
    target_id: str,
) -> dict:
    path, name = _target_file(store, workspace, kind, target_id)
    items = store.annotations(workspace, kind, target_id)
    if not items:
        raise ValueError("当前文档暂无可导出的批注")
    export_id = uid()
    suffix = path.suffix.lower()
    export_dir = store.root / workspace / "annotation_exports"
    export_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{export_id}{suffix}"
    output = export_dir / filename
    try:
        operations = export_annotated_copy(path, output, items)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    display_name = f"{Path(name).stem} · 已批注{suffix}"
    return {
        "id": export_id,
        "name": display_name,
        "file": filename,
        "annotation_count": len(items),
        "operations": operations,
        "download_url": (
            f"/api/workspaces/{workspace}/annotations/exports/{filename}"
            f"?name={display_name}"
        ),
    }


def annotation_export_file(store: Store, workspace: str, filename: str) -> Path:
    store.workspace(workspace)
    clean = Path(filename).name
    if clean != filename or not _EXPORT_FILE_RE.fullmatch(clean):
        raise NotFoundError("未找到导出的批注文件")
    target = store.root / workspace / "annotation_exports" / clean
    if not target.is_file():
        raise NotFoundError("未找到导出的批注文件")
    return target


def _encode_jpeg_url(image) -> str:
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="JPEG", quality=88)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def annotation_visual_blocks(
    store: Store,
    workspace: str,
    annotation_ids: list[str],
) -> tuple[list[dict], str]:
    """Build multimodal red-box + zoomed-crop image blocks and structured text for boxed QA."""
    items = store.annotations_by_ids(workspace, annotation_ids)
    if not items:
        return [], ""

    from PIL import Image, ImageDraw

    text_lines: list[str] = ["用户框选批注定位（坐标为页面归一化比例 0~1）："]
    image_blocks: list[dict] = []
    for idx, item in enumerate(items[:4], 1):
        bbox = item.get("bbox")
        page = item.get("page")
        kind = item["target_kind"]
        tid = item["target_id"]
        _, target_name = _target_file(store, workspace, kind, tid)
        coord_desc = (
            f"第 {page} 页，区域 (x={bbox['x']:.2f}, y={bbox['y']:.2f}, "
            f"w={bbox['w']:.2f}, h={bbox['h']:.2f})"
            if isinstance(bbox, dict) and page
            else f"位置 {item['address']}"
        )
        text_lines.append(
            f"[批注 #{idx}] 目标={target_name}（{kind}:{tid}）｜"
            f"{coord_desc}｜修改意见：{item['content']}"
        )
        if not (isinstance(bbox, dict) and page):
            continue
        try:
            page_path = render_target_page_file(store, workspace, kind, tid, int(page), dpi=150)
            with Image.open(page_path) as raw_img:
                img = raw_img.convert("RGB")
                iw, ih = img.size
                x0 = int(bbox["x"] * iw)
                y0 = int(bbox["y"] * ih)
                x1 = int(min(iw, (bbox["x"] + bbox["w"]) * iw))
                y1 = int(min(ih, (bbox["y"] + bbox["h"]) * ih))

                boxed = img.copy()
                draw = ImageDraw.Draw(boxed)
                line_w = max(3, int(min(iw, ih) * 0.004))
                draw.rectangle([x0, y0, x1, y1], outline=(225, 29, 72), width=line_w)
                if boxed.width > 1200:
                    scale = 1200 / boxed.width
                    boxed = boxed.resize((1200, max(1, int(boxed.height * scale))))

                pad_x = max(24, int((x1 - x0) * 0.14))
                pad_y = max(24, int((y1 - y0) * 0.18))
                cx0, cy0 = max(0, x0 - pad_x), max(0, y0 - pad_y)
                cx1, cy1 = min(iw, x1 + pad_x), min(ih, y1 + pad_y)
                cropped = img.crop((cx0, cy0, max(cx0 + 40, cx1), max(cy0 + 40, cy1)))
                if cropped.width > 1200:
                    scale = 1200 / cropped.width
                    cropped = cropped.resize((1200, max(1, int(cropped.height * scale))))

                image_blocks.append(
                    {
                        "type": "text",
                        "text": (
                            f"批注 #{idx}（{target_name} 第 {page} 页，"
                            f"红框为批注区域，意见：{item['content']}）："
                            "整页定位图与局部放大图如下："
                        ),
                    }
                )
                image_blocks.append(
                    {"type": "image_url", "image_url": {"url": _encode_jpeg_url(boxed)}}
                )
                image_blocks.append(
                    {"type": "image_url", "image_url": {"url": _encode_jpeg_url(cropped)}}
                )
        except Exception as exc:
            logger.warning(
                "生成批注视觉裁剪失败 workspace=%s annotation_id=%s error=%s",
                workspace,
                item["id"],
                type(exc).__name__,
            )

    summary_text = "\n".join(text_lines)
    if image_blocks:
        blocks = [{"type": "text", "text": summary_text}, *image_blocks]
    else:
        blocks = [{"type": "text", "text": summary_text}]
    return blocks, summary_text
