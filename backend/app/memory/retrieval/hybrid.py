"""Rank fusion and recency/confidence weighting."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime

RRF_K = 60


def reciprocal_rank_fusion(rankings: Sequence[Sequence[str]], *, k: int = RRF_K) -> dict[str, float]:
    """Fuse several best-first id lists: score(d) = sum 1 / (k + rank)."""
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, doc_id in enumerate(ranking, start=1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
    return fused


def recency_factor(ts: datetime | None, *, now: datetime | None = None, half_life_days: float = 30.0) -> float:
    """1.0 for brand-new, decaying exponentially towards 0 with the given half-life."""
    if ts is None:
        return 0.5
    now = now or datetime.now(UTC)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    age_days = max(0.0, (now - ts).total_seconds() / 86400.0)
    return math.exp(-math.log(2) * age_days / half_life_days)


def weight(
    score: float,
    *,
    confidence: float,
    updated_at: datetime | None,
    now: datetime | None = None,
    confidence_weight: float = 0.15,
    recency_weight: float = 0.05,
) -> float:
    """Gently modulate a relevance score: relevance dominates, confidence and recency break ties."""
    conf = min(1.0, max(0.0, confidence))
    c = (1.0 - confidence_weight) + confidence_weight * conf
    r = (1.0 - recency_weight) + recency_weight * recency_factor(updated_at, now=now)
    return score * c * r
