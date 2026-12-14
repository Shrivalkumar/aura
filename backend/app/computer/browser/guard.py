"""Navigation guard for the browser session.

Rules (applied to every *top-level* navigation, including redirects, link
clicks and popups — enforced both before ``goto`` and by a context-level route
handler that inspects navigation requests):

* only ``http`` and ``https`` schemes (``about:blank`` is allowed internally);
  ``file:``, ``chrome:``, ``javascript:``, ``data:``, ``blob:`` etc. are blocked;
* a host matching ``browser_blocked_domains`` is always blocked (a domain entry
  matches itself and all subdomains);
* if ``browser_allowed_domains`` is non-empty, the host must match one of them.

Subresources (images, scripts, XHR) are blocked only when their host matches a
*blocked* domain; the allowlist is not applied to subresources because pages
routinely load assets from CDNs.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from app.core.errors import PermissionDenied

ALLOWED_SCHEMES = frozenset({"http", "https"})
INTERNAL_URLS = frozenset({"about:blank"})


def _norm_domains(domains: Iterable[str]) -> list[str]:
    out = []
    for d in domains:
        d = d.strip().lower().lstrip(".")
        if d.startswith("*."):
            d = d[2:]
        if d:
            out.append(d)
    return out


def host_matches(host: str, domains: Iterable[str]) -> bool:
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in _norm_domains(domains))


class NavigationGuard:
    def __init__(self, allowed_domains: Iterable[str] = (), blocked_domains: Iterable[str] = ()) -> None:
        self.allowed = _norm_domains(allowed_domains)
        self.blocked = _norm_domains(blocked_domains)

    def violation(self, url: str) -> str | None:
        """Return a human-readable reason if ``url`` may not be navigated to, else None."""
        if url in INTERNAL_URLS:
            return None
        try:
            parts = urlsplit(url)
        except ValueError:
            return "malformed URL"
        scheme = parts.scheme.lower()
        if scheme not in ALLOWED_SCHEMES:
            return f"scheme '{scheme or '(none)'}:' is not allowed (only http/https)"
        host = (parts.hostname or "").lower()
        if not host:
            return "URL has no host"
        if host_matches(host, self.blocked):
            return f"domain '{host}' is blocked by policy"
        if self.allowed and not host_matches(host, self.allowed):
            return f"domain '{host}' is not in the allowed domain list"
        return None

    def check(self, url: str) -> None:
        reason = self.violation(url)
        if reason:
            raise PermissionDenied(f"navigation blocked: {reason}", details={"url": url[:500], "reason": reason})

    def subresource_blocked(self, url: str) -> bool:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            return False
        return bool(host) and host_matches(host, self.blocked)


_BARE_HOST_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?(/|\?|#|$)")


def normalize_url(url: str) -> str:
    """Add https:// to bare hosts like 'example.com/path'; leave explicit schemes untouched."""
    u = url.strip()
    if u in INTERNAL_URLS or "://" in u:
        return u
    if u.startswith("//"):
        return "https:" + u
    head = u.split("/")[0].split(":")[0].lower()
    if head in {"localhost", "127.0.0.1"} and _BARE_HOST_RX.match(u):
        return "http://" + u
    if _BARE_HOST_RX.match(u) and "." in head:
        return "https://" + u
    return u


__all__ = ["NavigationGuard", "host_matches", "normalize_url"]
