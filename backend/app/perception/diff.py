"""Observation diffing for verification and change detection."""

from __future__ import annotations

import difflib

import numpy as np
from pydantic import BaseModel, Field

from app.computer.base import Observation, Screenshot
from app.perception.screenshots import decode_png


class ObservationDiff(BaseModel):
    fingerprint_changed: bool
    url_changed: bool
    title_changed: bool
    text_changed: bool
    added_lines: list[str] = Field(default_factory=list)
    removed_lines: list[str] = Field(default_factory=list)
    added_elements: list[str] = Field(default_factory=list)  # "role: name"
    removed_elements: list[str] = Field(default_factory=list)
    pixel_change_ratio: float | None = None  # None when screenshots unavailable
    summary: str = ""

    @property
    def changed(self) -> bool:
        return (
            self.fingerprint_changed
            or self.url_changed
            or self.text_changed
            or (self.pixel_change_ratio is not None and self.pixel_change_ratio > 0.001)
        )


def pixel_change_ratio(a: Screenshot, b: Screenshot, *, size: int = 256, threshold: int = 24) -> float:
    """Fraction of pixels (on downscaled grayscale) whose intensity differs by > threshold."""
    ia = decode_png(a.png_b64).convert("L").resize((size, size))
    ib = decode_png(b.png_b64).convert("L").resize((size, size))
    da = np.asarray(ia, dtype=np.int16)
    db = np.asarray(ib, dtype=np.int16)
    return float(np.mean(np.abs(da - db) > threshold))


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def diff_observations(before: Observation, after: Observation, *, max_lines: int = 20) -> ObservationDiff:
    bl, al = _lines(before.text), _lines(after.text)
    added: list[str] = []
    removed: list[str] = []
    for op in difflib.ndiff(bl, al):
        if op.startswith("+ "):
            added.append(op[2:][:200])
        elif op.startswith("- "):
            removed.append(op[2:][:200])
    be = {f"{e.role}: {e.name}" for e in before.elements}
    ae = {f"{e.role}: {e.name}" for e in after.elements}
    ratio: float | None = None
    if before.screenshot is not None and after.screenshot is not None:
        ratio = round(pixel_change_ratio(before.screenshot, after.screenshot), 5)
    d = ObservationDiff(
        fingerprint_changed=bool(before.fingerprint or after.fingerprint) and before.fingerprint != after.fingerprint,
        url_changed=before.url != after.url,
        title_changed=before.title != after.title,
        text_changed=bl != al,
        added_lines=added[:max_lines],
        removed_lines=removed[:max_lines],
        added_elements=sorted(ae - be)[:max_lines],
        removed_elements=sorted(be - ae)[:max_lines],
        pixel_change_ratio=ratio,
    )
    parts: list[str] = []
    if d.url_changed:
        parts.append(f"url {before.url} -> {after.url}")
    if d.title_changed:
        parts.append("title changed")
    if d.text_changed:
        parts.append(f"text +{len(added)}/-{len(removed)} lines")
    if d.added_elements or d.removed_elements:
        parts.append(f"elements +{len(ae - be)}/-{len(be - ae)}")
    if ratio is not None:
        parts.append(f"pixels {ratio:.1%} changed")
    d.summary = "; ".join(parts) if d.changed else "no change detected"
    return d


__all__ = ["ObservationDiff", "diff_observations", "pixel_change_ratio"]
