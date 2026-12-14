"""Accessibility helpers: role normalization and ARIA snapshot parsing.

``parse_aria_snapshot`` understands the YAML-like format produced by
Playwright's ``locator.aria_snapshot()``::

    - heading "Welcome" [level=1]
    - link "Docs":
      - /url: /docs
    - textbox "Email": someone@example.com
    - button "Buy now" [disabled]
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

INTERACTIVE_ROLES: frozenset[str] = frozenset(
    {
        "button",
        "link",
        "textbox",
        "searchbox",
        "checkbox",
        "radio",
        "combobox",
        "listbox",
        "option",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "slider",
        "spinbutton",
        "switch",
        "tab",
        "treeitem",
    }
)

_ROLE_ALIASES = {
    "a": "link",
    "anchor": "link",
    "edit": "textbox",
    "text field": "textbox",
    "textfield": "textbox",
    "input": "textbox",
    "textarea": "textbox",
    "select": "combobox",
    "dropdown": "combobox",
    "pushbutton": "button",
    "push button": "button",
    "check box": "checkbox",
    "radio button": "radio",
    "radiobutton": "radio",
    "img": "image",
    "statictext": "text",
    "static text": "text",
    "label": "text",
}

_INPUT_TYPE_ROLES = {
    "button": "button",
    "submit": "button",
    "reset": "button",
    "image": "button",
    "checkbox": "checkbox",
    "radio": "radio",
    "range": "slider",
    "number": "spinbutton",
    "search": "searchbox",
    "email": "textbox",
    "tel": "textbox",
    "text": "textbox",
    "url": "textbox",
    "password": "textbox",
    "": "textbox",
}


def normalize_role(role: str | None = None, *, tag: str | None = None, input_type: str | None = None) -> str:
    """Map an explicit ARIA role, platform role, or HTML tag to a canonical role name."""
    if role and role.strip():
        full = " ".join(role.strip().lower().split())
        if full in _ROLE_ALIASES:
            return _ROLE_ALIASES[full]
        r = full.split()[0]
        return _ROLE_ALIASES.get(r, r)
    t = (tag or "").lower()
    if t == "input":
        return _INPUT_TYPE_ROLES.get((input_type or "").lower(), "textbox")
    if t in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return "heading"
    implicit = {
        "a": "link",
        "button": "button",
        "textarea": "textbox",
        "select": "combobox",
        "option": "option",
        "img": "image",
        "nav": "navigation",
        "main": "main",
        "form": "form",
        "table": "table",
        "summary": "button",
    }
    if t in implicit:
        return implicit[t]
    return _ROLE_ALIASES.get(t, "generic") if t else "generic"


def is_interactive_role(role: str) -> bool:
    return normalize_role(role) in INTERACTIVE_ROLES


class AriaNode(BaseModel):
    role: str
    name: str = ""
    value: str | None = None
    depth: int = 0
    attributes: dict[str, str] = Field(default_factory=dict)
    props: dict[str, str] = Field(default_factory=dict)  # e.g. /url


_LINE_RX = re.compile(
    r"""^(?P<indent>\s*)-\s+
        (?P<role>[A-Za-z][\w-]*)
        (?:\s+"(?P<name>(?:[^"\\]|\\.)*)")?
        (?P<attrs>(?:\s*\[[^\]]*\])*)
        \s*(?::\s*(?P<value>.*))?$""",
    re.X,
)
_PROP_RX = re.compile(r"^(?P<indent>\s*)-\s+/(?P<key>[\w-]+):\s*(?P<value>.*)$")
_TEXT_RX = re.compile(r"^(?P<indent>\s*)-\s+text:\s*(?P<value>.*)$")
_ATTR_RX = re.compile(r"\[([^\]=]+)(?:=([^\]]*))?\]")


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
    return s.replace('\\"', '"')


def parse_aria_snapshot(snapshot: str, *, max_nodes: int = 2000) -> list[AriaNode]:
    nodes: list[AriaNode] = []
    for raw in snapshot.splitlines():
        if not raw.strip():
            continue
        if m := _PROP_RX.match(raw):
            if nodes:
                nodes[-1].props[m.group("key")] = _unquote(m.group("value"))
            continue
        if m := _TEXT_RX.match(raw):
            depth = len(m.group("indent")) // 2
            nodes.append(AriaNode(role="text", name=_unquote(m.group("value")), depth=depth))
        elif m := _LINE_RX.match(raw):
            depth = len(m.group("indent")) // 2
            attrs = {k.strip(): (v or "true").strip() for k, v in _ATTR_RX.findall(m.group("attrs") or "")}
            value = m.group("value")
            value = _unquote(value) if value and value.strip() else None
            name = (m.group("name") or "").replace('\\"', '"')
            nodes.append(
                AriaNode(role=normalize_role(m.group("role")), name=name, value=value, depth=depth, attributes=attrs)
            )
        if len(nodes) >= max_nodes:
            break
    return nodes


__all__ = ["INTERACTIVE_ROLES", "AriaNode", "is_interactive_role", "normalize_role", "parse_aria_snapshot"]
