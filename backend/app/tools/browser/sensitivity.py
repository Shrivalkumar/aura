"""Heuristics deciding whether a browser or desktop action is SENSITIVE (outward-facing / irreversible).

Fail-safe: when the target element cannot be identified from the session's
last observation, the action is treated as SENSITIVE.

``desktop_label_reason`` applies the browser vocabulary plus desktop-specific words
(sign in, allow, trash, quit, shut down...) to accessibility labels of native apps.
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


# Extra words for native (desktop) controls: authentication/permission prompts, trash and
# system power actions. Kept separate so browser behaviour is unchanged.
DESKTOP_EXTRA_WORDS = (
    "sign in",
    "signin",
    "log in",
    "login",
    "log out",
    "logout",
    "sign out",
    "allow",
    "always allow",
    "authorize",
    "authorise",
    "grant",
    "approve",
    "accept",
    "agree",
    "unlock",
    "password",
    "trash",
    "move to trash",
    "empty trash",
    "bin",
    "erase",
    "format",
    "discard",
    "don't save",
    "overwrite",
    "replace",
    "quit",
    "force quit",
    "shut down",
    "restart",
    "lock screen",
    "sleep",
    "install",
    "uninstall",
    "upgrade",
    "share",
    "reply",
    "forward",
    "call",
    "pay now",
)
_DESKTOP_RX = re.compile(
    r"(?<![a-z])("
    + "|".join(re.escape(w).replace(r"\ ", r"[\s_-]?") for w in (*SENSITIVE_WORDS, *DESKTOP_EXTRA_WORDS))
    + r")(?![a-z])"
)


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


# Generic confirm buttons are only sensitive inside a dialog/sheet ("Delete 3 items?" -> OK).
_DIALOG_CONFIRM = frozenset({"ok", "yes", "continue", "proceed", "done", "apply", "save", "open", "run"})


def desktop_label_reason(*texts: str | None) -> str | None:
    """Why a native control with these labels (title/description/value/help) is sensitive, or None."""
    for t in texts:
        if t and (m := _DESKTOP_RX.search(_norm(t).replace("\u2019", "'"))):
            return f"label matches '{m.group(1)}'"
    return None


def desktop_element_reason(el: UIElement) -> str | None:
    """Sensitivity of a desktop (accessibility/OCR) element: secure field or a sensitive label."""
    if el.attributes.get("secure") == "true":
        return "secure (password) text field"
    if el.attributes.get("in_dialog") == "true" and _norm(el.name).strip(" .…") in _DIALOG_CONFIRM:
        return f"confirmation button '{el.name}' in a dialog"
    return desktop_label_reason(el.name, el.value, el.attributes.get("description"), el.attributes.get("placeholder"))


__all__ = [
    "DESKTOP_EXTRA_WORDS",
    "HREF_WORDS",
    "SENSITIVE_WORDS",
    "desktop_element_reason",
    "desktop_label_reason",
    "sensitive_reason",
]
