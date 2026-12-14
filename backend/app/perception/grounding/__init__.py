"""Element grounding: map a natural-language description to UI elements.

Lexical/fuzzy matching over role + accessible name (+ value and selected
attributes). Vision grounding is pluggable via a ``VisionGrounder`` callback
supplied by the caller — this module never calls an LLM itself.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from difflib import SequenceMatcher

from app.computer.base import BBox, Observation, Screenshot, UIElement
from app.perception.accessibility import normalize_role

VisionGrounder = Callable[[Screenshot, str], Awaitable[BBox | None]]

_WORD = re.compile(r"[a-z0-9]+")
_ROLE_WORDS = {
    "button": "button",
    "btn": "button",
    "link": "link",
    "anchor": "link",
    "field": "textbox",
    "input": "textbox",
    "textbox": "textbox",
    "box": "textbox",
    "searchbox": "searchbox",
    "checkbox": "checkbox",
    "radio": "radio",
    "dropdown": "combobox",
    "select": "combobox",
    "combobox": "combobox",
    "heading": "heading",
    "title": "heading",
    "tab": "tab",
    "menu": "menuitem",
}
_STOP = {
    "the",
    "a",
    "an",
    "on",
    "to",
    "of",
    "in",
    "for",
    "click",
    "press",
    "tap",
    "type",
    "into",
    "with",
    "that",
    "and",
}


def _tokens(s: str) -> list[str]:
    return _WORD.findall(s.lower())


def score_element(el: UIElement, description: str) -> float:
    """Score in [0, 1] for how well ``el`` matches ``description``."""
    desc = description.strip().lower()
    if not desc:
        return 0.0
    words = [w for w in _tokens(desc) if w not in _STOP]
    wanted_roles = {_ROLE_WORDS[w] for w in words if w in _ROLE_WORDS}
    content_words = [w for w in words if w not in _ROLE_WORDS] or words
    role = normalize_role(el.role)
    haystack_parts = [el.name, el.value or ""] + [
        el.attributes.get(k, "") for k in ("placeholder", "id", "name", "aria-label", "title", "alt", "type")
    ]
    haystack = " ".join(p for p in haystack_parts if p).lower()
    name = el.name.lower().strip()
    if not haystack:
        return 0.0
    hay_tokens = set(_tokens(haystack))
    phrase = " ".join(content_words)

    if phrase and name == phrase:
        lexical = 1.0
    elif phrase and phrase in name:
        lexical = 0.85 + 0.1 * (len(phrase) / max(len(name), 1))
    else:
        overlap = sum(1 for w in content_words if w in hay_tokens) / max(len(content_words), 1)
        partial = sum(
            1 for w in content_words if any(t.startswith(w) or w.startswith(t) for t in hay_tokens if len(t) > 2)
        )
        partial_ratio = partial / max(len(content_words), 1)
        fuzzy = SequenceMatcher(None, phrase, name).ratio() if name else 0.0
        lexical = max(0.75 * overlap, 0.6 * partial_ratio, 0.7 * fuzzy)

    score = lexical
    if wanted_roles:
        if role in wanted_roles or (role == "searchbox" and "textbox" in wanted_roles):
            score = min(1.0, score + 0.15) if lexical > 0 else 0.3
        else:
            score *= 0.6
    if el.interactive:
        score = min(1.0, score + 0.03)
    return round(score, 4)


def find_element(
    observation: Observation,
    description: str,
    *,
    limit: int = 5,
    min_score: float = 0.3,
    interactive_only: bool = False,
) -> list[tuple[UIElement, float]]:
    """Return the best-matching elements, highest score first."""
    scored: list[tuple[UIElement, float]] = []
    for el in observation.elements:
        if interactive_only and not el.interactive:
            continue
        s = score_element(el, description)
        if s >= min_score:
            scored.append((el, s))
    scored.sort(key=lambda t: t[1], reverse=True)
    return scored[:limit]


def element_at(observation: Observation, x: float, y: float) -> UIElement | None:
    """Smallest element whose bbox contains the point (interactive preferred)."""
    best: UIElement | None = None
    best_key: tuple[int, float] | None = None
    for el in observation.elements:
        b = el.bbox
        if b is None or not (b.x <= x <= b.x + b.width and b.y <= y <= b.y + b.height):
            continue
        key = (0 if el.interactive else 1, b.width * b.height)
        if best_key is None or key < best_key:
            best, best_key = el, key
    return best


async def ground(
    observation: Observation,
    description: str,
    *,
    vision: VisionGrounder | None = None,
    min_score: float = 0.6,
) -> tuple[UIElement | None, BBox | None, str]:
    """Resolve a description to an element (lexical) or a bbox (vision fallback).

    Returns ``(element, bbox, method)`` where method is "lexical", "vision" or "none".
    """
    matches = find_element(observation, description, limit=1, min_score=min_score)
    if matches:
        el = matches[0][0]
        return el, el.bbox, "lexical"
    if vision is not None and observation.screenshot is not None:
        bbox = await vision(observation.screenshot, description)
        if bbox is not None:
            hit = element_at(observation, *bbox.center)
            return hit, bbox, "vision"
    return None, None, "none"


__all__ = ["VisionGrounder", "element_at", "find_element", "ground", "score_element"]
