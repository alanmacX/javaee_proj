"""Image source parsing, metadata inspection, and PDF conversion (.png / .jpg / .jpeg)."""

from collections.abc import Callable
from io import BytesIO
from pathlib import Path

from PIL import Image, UnidentifiedImageError

IMAGE_FORMATS = frozenset({".png", ".jpg", ".jpeg"})
MAX_IMAGE_PIXELS = 50_000_000


def _open_verified(path: Path) -> Image.Image:
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(path) as probe:
            probe.verify()
        img = Image.open(path)
        img.load()
        return img
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError(f"无法解析图片文件：{path.name}") from exc


def image_structure(path: Path) -> dict:
    """Return image dimensions, format, and color mode."""
    with _open_verified(path) as img:
        w, h = img.size
        return {
            "width": w,
            "height": h,
            "format": img.format or path.suffix.lstrip(".").upper(),
            "mode": img.mode,
        }


def read_image(path: Path, add: Callable[..., None]) -> None:
    """Index a verified image file as a single inspectable block."""
    info = image_structure(path)
    add(
        "image:0",
        f"[图片 {info['format']} {info['width']}x{info['height']}]",
        width=info["width"],
        height=info["height"],
        format=info["format"],
    )


def image_to_pdf_bytes(path: Path) -> bytes:
    """Convert a PNG/JPEG image into single-page RGB PDF bytes."""
    with _open_verified(path) as img:
        if img.mode in {"RGBA", "LA"} or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            canvas.paste(rgba, mask=rgba.split()[-1])
            rgb = canvas
        elif img.mode != "RGB":
            rgb = img.convert("RGB")
        else:
            rgb = img.copy()
        buf = BytesIO()
        rgb.save(buf, format="PDF", resolution=150.0)
        return buf.getvalue()
