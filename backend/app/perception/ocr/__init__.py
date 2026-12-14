"""OCR layer (RapidOCR, ONNX runtime) — optional.

The engine is loaded lazily on first use; if ``rapidocr-onnxruntime`` is not
installed ``available()`` returns False and ``recognize`` raises
``BackendUnavailable``. OCR runs in a worker thread so it never blocks the loop.
"""

from __future__ import annotations

import asyncio
import importlib.util
import threading
from typing import Any

import numpy as np

from app.computer.base import BBox, Screenshot, UIElement
from app.core.errors import BackendUnavailable
from app.perception.screenshots import decode_png


class OCRLine(UIElement):
    """A recognized text line (``UIElement`` with source="ocr")."""

    confidence: float = 0.0


class OCREngine:
    def __init__(self, *, min_confidence: float = 0.5, max_lines: int = 300) -> None:
        self.min_confidence = min_confidence
        self.max_lines = max_lines
        self._engine: Any = None
        self._lock = threading.Lock()
        self._load_error: str | None = None

    @staticmethod
    def installed() -> bool:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None

    def available(self) -> bool:
        return self._load_error is None and self.installed()

    def status(self) -> tuple[bool, str]:
        if not self.installed():
            return False, "rapidocr-onnxruntime not installed (pip install '.[perception]')"
        if self._load_error:
            return False, f"OCR failed to load: {self._load_error}"
        return True, "rapidocr-onnxruntime" + (" (loaded)" if self._engine is not None else " (lazy)")

    def _get(self) -> Any:
        with self._lock:
            if self._engine is None:
                if not self.installed():
                    raise BackendUnavailable("OCR unavailable: rapidocr-onnxruntime not installed")
                try:
                    from rapidocr_onnxruntime import RapidOCR

                    self._engine = RapidOCR()
                except Exception as exc:
                    self._load_error = str(exc)[:200]
                    raise BackendUnavailable(f"OCR engine failed to load: {exc}") from exc
            return self._engine

    def recognize_sync(self, shot: Screenshot, *, ref_prefix: str = "o") -> list[OCRLine]:
        engine = self._get()
        img = decode_png(shot.png_b64).convert("RGB")
        arr = np.asarray(img)
        try:
            result, _elapse = engine(arr)
        except Exception as exc:
            raise BackendUnavailable(f"OCR failed: {exc}") from exc
        lines: list[OCRLine] = []
        for i, item in enumerate(result or []):
            box, text, score = item[0], str(item[1]), float(item[2])
            if score < self.min_confidence or not text.strip():
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            lines.append(
                OCRLine(
                    ref=f"{ref_prefix}{i + 1}",
                    role="text",
                    name=text.strip(),
                    bbox=BBox(x=min(xs), y=min(ys), width=max(xs) - min(xs), height=max(ys) - min(ys)),
                    source="ocr",
                    interactive=False,
                    confidence=round(score, 3),
                )
            )
            if len(lines) >= self.max_lines:
                break
        return lines

    async def recognize(self, shot: Screenshot, *, ref_prefix: str = "o") -> list[OCRLine]:
        return await asyncio.to_thread(self.recognize_sync, shot, ref_prefix=ref_prefix)


def lines_to_text(lines: list[OCRLine]) -> str:
    """Join OCR lines in reading order (top-to-bottom, then left-to-right)."""

    def key(line: OCRLine) -> tuple[int, float]:
        b = line.bbox
        return (round(b.y / 12), b.x) if b else (0, 0.0)

    return "\n".join(line.name for line in sorted(lines, key=key))


__all__ = ["OCREngine", "OCRLine", "lines_to_text"]
