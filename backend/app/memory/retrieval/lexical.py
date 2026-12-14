"""Dependency-free lexical retrieval: tokenizer + Okapi BM25."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

_TOKEN_RX = re.compile(r"[a-z0-9]+(?:[+#]+)?")

STOPWORDS: frozenset[str] = frozenset(
    """a an and are as at be but by for from has have i if in into is it its me my of on or our so that the their
    them then there these they this to was we were what when where which who will with you your do does did can
    could should would please want need like use using used just also than about all any some how""".split()  # noqa: SIM905
)


def _stem(tok: str) -> str:
    """Tiny, deterministic suffix stripper (good enough to match plurals/tenses)."""
    if len(tok) <= 3 or tok.isdigit():
        return tok
    for suffix, min_len in (("ies", 5), ("ing", 6), ("ed", 5), ("es", 5), ("s", 4)):
        if tok.endswith(suffix) and len(tok) >= min_len:
            if suffix == "ies":
                return tok[:-3] + "y"
            if suffix == "es" and not tok.endswith(("ses", "xes", "zes", "ches", "shes")):
                return tok[:-1]
            if suffix == "s" and tok.endswith("ss"):
                return tok
            return tok[: -len(suffix)]
    return tok


def tokenize(text: str, *, keep_stopwords: bool = False) -> list[str]:
    toks = _TOKEN_RX.findall(text.lower())
    return [_stem(t) for t in toks if keep_stopwords or t not in STOPWORDS]


class BM25:
    """Okapi BM25 over a small in-memory corpus (one call per search)."""

    def __init__(self, documents: Sequence[list[str]], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.docs = [Counter(d) for d in documents]
        self.lengths = [len(d) for d in documents]
        self.n = len(documents)
        self.avgdl = (sum(self.lengths) / self.n) if self.n else 0.0
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(d.keys())
        self.idf = {t: math.log((self.n - f + 0.5) / (f + 0.5) + 1.0) for t, f in df.items()}

    def score(self, query: list[str], index: int) -> float:
        doc = self.docs[index]
        dl = self.lengths[index]
        denom_norm = self.k1 * (1 - self.b + self.b * (dl / self.avgdl if self.avgdl else 0.0))
        total = 0.0
        for term in set(query):
            tf = doc.get(term, 0)
            if not tf:
                continue
            total += self.idf.get(term, 0.0) * (tf * (self.k1 + 1)) / (tf + denom_norm)
        return total

    def rank(self, query: list[str]) -> list[tuple[int, float]]:
        """Return (doc index, score) for documents with a positive score, best first."""
        scored = [(i, self.score(query, i)) for i in range(self.n)]
        return sorted((s for s in scored if s[1] > 0), key=lambda s: -s[1])
