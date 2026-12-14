"""Heuristics deciding whether a browser action is SENSITIVE (outward-facing / irreversible).

Fail-safe: when the target element cannot be identified from the session's
last observation, the action is treated as SENSITIVE.
"""

from __future__ import annotations

import re

from app.computer.base import UIElement

SENSITIVE_WORDS = (
    "submit",
    "send",
    "buy",
    "purchase",
    "pay",
    "order",
    "checkout",
    "check out",
    "delete",
    "remove",
    "publish",
    "post",
    "confirm",
    "transfer",
    "sign up",
    "signup",
    "register",
    "subscribe",
    "unsubscribe",
)
# hrefs are noisier (e.g. /blog/post/1), so only clearly destructive/financial words count there
HREF_WORDS = ("delete", "remove", "checkout", "purchase", "buy", "pay", "transfer", "unsubscribe")

_RX = re.compile(
    r"(?<![a-z])(" + "|".join(re.escape(w).replace(r"\ ", r"[\s_-]?") for w in SENSITIVE_WORDS) + r")(?![a-z])"
)
_HREF_RX = re.compile(r"(?<![a-z])(" + "|".join(HREF_WORDS) + r")(?![a-z])")
_CAMEL = re.compile(r"([a-z])([A-Z])")


def _norm(s: str) -> str:
    return _CAMEL.sub(r"\1 \2", s).lower()


def sensitive_reason(el: UIElement) -> str | None:
    """Return why clicking ``el`` is sensitive, or None."""
    a = el.attributes
    tag = a.get("tag", "")
    typ = a.get("type", "").lower()
    if tag == "input" and typ in {"submit", "image"}:
        return "form submit input"
    if tag == "button" and a.get("in_form") == "true" and typ in {"", "submit"}:
        return "form submit button"
    texts = [el.name, el.value or ""] + [
        a.get(k, "") for k in ("id", "name", "class", "aria-label", "title", "formaction")
    ]
    for t in texts:
        if t and (m := _RX.search(_norm(t))):
            return f"label matches '{m.group(1)}'"
    href = a.get("href", "")
    if href and (m := _HREF_RX.search(href.lower())):
        return f"link target matches '{m.group(1)}'"
    return None


__all__ = ["HREF_WORDS", "SENSITIVE_WORDS", "sensitive_reason"]
