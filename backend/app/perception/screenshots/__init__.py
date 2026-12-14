"""Screenshot helpers: PNG encode/decode, downscaling and persistence.

Screenshots are stored under ``<data_dir>/screenshots/<id>.png``. Ids are
random hex strings, validated before any filesystem access so a caller can
never escape the screenshots directory.
"""

from __future__ import annotations

import base64
import io
import re
import uuid
from pathlib import Path

from PIL import Image
from pydantic import BaseModel

from app.computer.base import Screenshot
from app.core.errors import NotFoundError, ValidationFailure

_ID_RX = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class SavedScreenshot(BaseModel):
    id: str
    path: str
    width: int
    height: int
    size_bytes: int


def new_screenshot_id() -> str:
    return uuid.uuid4().hex


def encode_png(image: Image.Image) -> str:
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=False)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def png_bytes_to_b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode_png(png_b64: str) -> Image.Image:
    try:
        raw = base64.b64decode(png_b64, validate=True)
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception as exc:
        raise ValidationFailure(f"invalid PNG data: {exc}") from exc
    return img


def image_size(png_b64: str) -> tuple[int, int]:
    img = decode_png(png_b64)
    return img.width, img.height


def downscale(image: Image.Image, max_side: int = 1024) -> Image.Image:
    """Return a copy whose longest side is at most ``max_side`` (aspect preserved)."""
    w, h = image.size
    scale = max_side / max(w, h)
    if scale >= 1:
        return image.copy()
    return image.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)


def downscale_screenshot(shot: Screenshot, max_side: int = 1024) -> Screenshot:
    img = downscale(decode_png(shot.png_b64), max_side)
    return Screenshot(png_b64=encode_png(img), width=img.width, height=img.height, source=shot.source)


def screenshots_dir(data_dir: Path) -> Path:
    d = Path(data_dir) / "screenshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_screenshot(shot: Screenshot, data_dir: Path, screenshot_id: str | None = None) -> SavedScreenshot:
    sid = screenshot_id or new_screenshot_id()
    if not _ID_RX.match(sid):
        raise ValidationFailure("invalid screenshot id", details={"id": sid})
    raw = base64.b64decode(shot.png_b64)
    path = screenshots_dir(data_dir) / f"{sid}.png"
    path.write_bytes(raw)
    return SavedScreenshot(id=sid, path=str(path), width=shot.width, height=shot.height, size_bytes=len(raw))


def load_screenshot(screenshot_id: str, data_dir: Path) -> bytes:
    if not _ID_RX.match(screenshot_id):
        raise ValidationFailure("invalid screenshot id", details={"id": screenshot_id})
    path = Path(data_dir) / "screenshots" / f"{screenshot_id}.png"
    if not path.is_file():
        raise NotFoundError(f"screenshot not found: {screenshot_id}")
    return path.read_bytes()


__all__ = [
    "SavedScreenshot",
    "decode_png",
    "downscale",
    "downscale_screenshot",
    "encode_png",
    "image_size",
    "load_screenshot",
    "new_screenshot_id",
    "png_bytes_to_b64",
    "save_screenshot",
    "screenshots_dir",
]
