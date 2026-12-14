"""Perception: screenshots, OCR, accessibility parsing, grounding and diffing."""

from app.perception.diff import ObservationDiff, diff_observations
from app.perception.engine import PerceptionEngine

__all__ = ["ObservationDiff", "PerceptionEngine", "diff_observations"]
