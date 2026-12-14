"""Lexical skill matching (objective -> candidate skills)."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from typing import TypeVar

from app.memory.retrieval.lexical import tokenize
from app.skills.models import SkillDefinition, SkillRecord

S = TypeVar("S", SkillDefinition, SkillRecord)


def _definition(skill: SkillDefinition | SkillRecord) -> SkillDefinition:
    return skill.definition if isinstance(skill, SkillRecord) else skill


def _skill_tokens(defn: SkillDefinition) -> Counter[str]:
    name = defn.name.replace("_", " ")
    text = " ".join([name, name, defn.description, *defn.expected_outcomes])  # name counts double
    return Counter(tokenize(text))


def match_skill[S: (SkillDefinition, SkillRecord)](
    objective: str, skills: Sequence[S], *, min_score: float = 0.15
) -> list[tuple[S, float]]:
    """Score skills by IDF-weighted overlap with the objective; returns (skill, score in [0, 1]) best first."""
    query = set(tokenize(objective))
    if not query or not skills:
        return []
    docs = [_skill_tokens(_definition(s)) for s in skills]
    n = len(docs)
    df: Counter[str] = Counter()
    for d in docs:
        df.update(d.keys())
    idf = {t: math.log(1 + (n + 1) / (df.get(t, 0) + 0.5)) for t in query}
    total = sum(idf.values()) or 1.0
    out: list[tuple[S, float]] = []
    for skill, doc in zip(skills, docs, strict=True):
        matched = sum(idf[t] for t in query if t in doc)
        name_tokens = set(tokenize(_definition(skill).name.replace("_", " ")))
        name_cover = len(name_tokens & query) / len(name_tokens) if name_tokens else 0.0
        score = 0.7 * (matched / total) + 0.3 * name_cover
        if score >= min_score:
            out.append((skill, round(score, 4)))
    return sorted(out, key=lambda x: -x[1])
