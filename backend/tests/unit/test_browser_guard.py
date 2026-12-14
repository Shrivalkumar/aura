from __future__ import annotations

import pytest

from app.computer.base import UIElement
from app.computer.browser.guard import NavigationGuard, host_matches, normalize_url
from app.core.errors import PermissionDenied
from app.tools.browser import build_browser_tools, decode_result_url, sensitive_reason


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "chrome://settings",
        "javascript:alert(1)",
        "data:text/html,hi",
        "ftp://x.org/",
        "about:config",
    ],
)
def test_blocks_non_http_schemes(url: str) -> None:
    with pytest.raises(PermissionDenied):
        NavigationGuard().check(url)


def test_domain_rules() -> None:
    g = NavigationGuard(allowed_domains=["example.com"], blocked_domains=["bad.example.com"])
    g.check("https://example.com/a")
    g.check("https://www.example.com/")
    with pytest.raises(PermissionDenied):
        g.check("https://bad.example.com/")  # block wins over allow
    with pytest.raises(PermissionDenied):
        g.check("https://evil.com/?q=example.com")
    with pytest.raises(PermissionDenied):
        g.check("https://notexample.com/")
    assert NavigationGuard().violation("http://127.0.0.1:8000/") is None  # empty allowlist = all
    assert NavigationGuard().violation("about:blank") is None
    assert NavigationGuard(blocked_domains=["ads.net"]).subresource_blocked("https://cdn.ads.net/x.js")
    assert host_matches("A.B.example.com", ["*.example.com"])


def test_normalize_url() -> None:
    assert normalize_url("example.com/x") == "https://example.com/x"
    assert normalize_url("localhost:8000/a") == "http://localhost:8000/a"
    assert normalize_url("javascript:alert(1)") == "javascript:alert(1)"
    assert normalize_url("https://a.b") == "https://a.b"


def _el(name: str, **attrs: str) -> UIElement:
    return UIElement(ref="e1", role="button", name=name, interactive=True, attributes=attrs)


def test_sensitive_reason() -> None:
    assert sensitive_reason(_el("Buy now", tag="button", type="button"))
    assert sensitive_reason(_el("Place order", tag="button"))
    assert sensitive_reason(_el("Sign up", tag="a"))
    assert sensitive_reason(_el("Go", tag="button", in_form="true"))  # implicit submit
    assert sensitive_reason(_el("Go", tag="input", type="submit"))
    assert sensitive_reason(_el("x", tag="a", href="/item/7/delete"))
    assert sensitive_reason(_el("", tag="button", id="submitButton"))
    assert sensitive_reason(_el("Unsubscribe", tag="a"))
    assert sensitive_reason(_el("Next page", tag="a", href="/blog/post/2")) is None
    assert sensitive_reason(_el("Increment", tag="button", type="button")) is None
    assert sensitive_reason(_el("Postal code", tag="label")) is None
    assert sensitive_reason(_el("Go", tag="button", type="button", in_form="true")) is None


def test_decode_result_url() -> None:
    assert decode_result_url("//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fp%3Fa%3D1&rut=x") == (
        "https://example.com/p?a=1"
    )
    assert decode_result_url("https://duckduckgo.com/y.js?ad=1") is None
    assert decode_result_url("https://python.org/") == "https://python.org/"
    assert decode_result_url("javascript:x") is None


def test_build_browser_tools_specs() -> None:
    tools = build_browser_tools()
    names = {t.spec.name for t in tools}
    assert names == {
        "browser_navigate",
        "browser_observe",
        "browser_extract",
        "browser_search",
        "browser_click",
        "browser_type",
        "browser_press_key",
        "browser_scroll",
        "browser_back",
        "browser_wait_for",
        "browser_screenshot",
    }
    for t in tools:
        d = t.describe()
        assert d["input_schema"]["type"] == "object"
        for prop in d["input_schema"].get("properties", {}).values():
            assert prop.get("description"), f"{t.spec.name} field lacks description"
