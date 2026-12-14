from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np

from app.memory.guard import find_sensitive, luhn_valid, redact_sensitive
from app.memory.retrieval import BM25, cosine_rank, pack_vector, recency_factor, reciprocal_rank_fusion, tokenize
from app.memory.retrieval.hybrid import weight


def test_tokenize_stems_and_drops_stopwords() -> None:
    assert tokenize("The Reports are running") == ["report", "runn"]
    assert tokenize("C++ and C# projects") == ["c++", "c#", "project"]


def test_bm25_ranks_relevant_first() -> None:
    docs = [tokenize(t) for t in ["python tests pytest", "deploy kubernetes cluster", "python virtual env"]]
    ranked = BM25(docs).rank(tokenize("pytest tests"))
    assert ranked[0][0] == 0 and all(s > 0 for _, s in ranked)
    assert BM25([]).rank(["x"]) == []


def test_cosine_rank_skips_mismatched_dims() -> None:
    cands = [("a", np.array([1, 0], dtype=np.float32)), ("b", np.array([0.6, 0.8], dtype=np.float32))]
    cands.append(("c", np.array([1, 0, 0], dtype=np.float32)))
    out = cosine_rank([1.0, 0.0], cands)
    assert [i for i, _ in out] == ["a", "b"]
    assert cosine_rank([0.0, 0.0], cands) == []


def test_pack_roundtrip() -> None:
    blob = pack_vector([0.5, -1.25, 3.0])
    assert np.allclose(np.frombuffer(blob, dtype="<f4"), [0.5, -1.25, 3.0])


def test_rrf_and_weights() -> None:
    fused = reciprocal_rank_fusion([["a", "b"], ["b", "c"]])
    assert max(fused, key=lambda k: fused[k]) == "b"
    now = datetime.now(UTC)
    assert recency_factor(now, now=now) == 1.0
    assert abs(recency_factor(now - timedelta(days=30), now=now) - 0.5) < 1e-6
    assert weight(1.0, confidence=1.0, updated_at=now, now=now) > weight(1.0, confidence=0.2, updated_at=now, now=now)


def test_luhn_and_redaction() -> None:
    assert luhn_valid("4111111111111111") and not luhn_valid("4111111111111112")
    assert "payment_card" in find_sensitive("pay with 4111-1111-1111-1111")
    assert find_sensitive("nothing to see here") == []
    red = redact_sensitive("password: hunter2 and card 4111 1111 1111 1111")
    assert "hunter2" not in red and "4111" not in red
