"""Cosine-similarity scoring with numpy (the "sqlite-vector" backend)."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import numpy.typing as npt


def cosine_rank(
    query: Sequence[float] | npt.NDArray[np.floating],
    candidates: Sequence[tuple[str, npt.NDArray[np.float32]]],
    *,
    min_similarity: float = 0.0,
    limit: int | None = None,
) -> list[tuple[str, float]]:
    """Rank ``(id, vector)`` candidates by cosine similarity to ``query``.

    Vectors whose dimension differs from the query are skipped (a model change
    without re-embedding must not crash retrieval).
    """
    q = np.asarray(query, dtype=np.float32)
    qn = float(np.linalg.norm(q))
    if qn == 0.0 or not candidates:
        return []
    ids: list[str] = []
    vecs: list[npt.NDArray[np.float32]] = []
    for cid, vec in candidates:
        if vec.shape == q.shape:
            ids.append(cid)
            vecs.append(vec)
    if not vecs:
        return []
    mat = np.vstack(vecs)
    norms = np.linalg.norm(mat, axis=1)
    norms[norms == 0.0] = 1.0
    sims = (mat @ q) / (norms * qn)
    order = np.argsort(-sims)
    out = [(ids[i], float(sims[i])) for i in order if float(sims[i]) > min_similarity]
    return out[:limit] if limit is not None else out
