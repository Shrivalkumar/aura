from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

import pytest

from app.computer.browser.session import BrowserSession
from app.config.settings import Settings
from app.core.errors import BackendUnavailable, ElementNotFound, PermissionDenied
from app.perception.accessibility import parse_aria_snapshot
from app.perception.diff import diff_observations
from tests.fixtures.web.server import LocalServer

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def server() -> Iterator[LocalServer]:
    with LocalServer() as srv:
        yield srv


@pytest.fixture
async def session(settings: Settings) -> AsyncIterator[BrowserSession]:
    s = BrowserSession(settings)
    await s.start()
    yield s
    await s.close()


async def test_navigate_and_observe_assigns_refs(session: BrowserSession, server: LocalServer) -> None:
    res = await session.navigate(server.url("form.html"))
    assert res.status == 200 and res.title == "Signup Form" and not res.redirected
    obs = await session.observe(screenshot=True)
    assert obs.perception_layers == ["dom", "accessibility"]
    assert obs.screenshot is not None and (obs.screenshot.width, obs.screenshot.height) == (1280, 800)
    by_name = {e.name: e for e in obs.elements}
    assert by_name["Email address"].role == "textbox" and by_name["Email address"].interactive
    assert by_name["Subscribe"].role == "button" and by_name["Subscribe"].attributes["in_form"] == "true"
    assert by_name["Newsletter signup"].role == "heading" and not by_name["Newsletter signup"].interactive
    assert by_name["Plan"].role == "combobox" and by_name["Plan"].value == "Free"
    assert by_name["I agree"].value == "unchecked"
    assert all(e.ref.startswith("e") for e in obs.elements)
    assert len({e.ref for e in obs.elements}) == len(obs.elements)
    # refs are stable across observations
    again = await session.observe(screenshot=False)
    assert {e.name: e.ref for e in again.elements} == {e.name: e.ref for e in obs.elements}
    assert again.fingerprint == obs.fingerprint
    assert len(obs.fingerprint) == 64


async def test_refs_unique_across_navigation(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("form.html"))
    first = await session.observe(screenshot=False)
    await session.navigate(server.url("counter.html"))
    second = await session.observe(screenshot=False)
    assert not ({e.ref for e in first.elements} & {e.ref for e in second.elements})
    stale = first.elements[1].ref
    with pytest.raises(ElementNotFound) as ei:
        await session.click(ref=stale)
    assert ei.value.details["reason"] in {"stale", "unknown"}
    assert "observe" in ei.value.details["hint"]


async def test_click_changes_state_and_diff(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("counter.html"))
    before = await session.observe(screenshot=True)
    inc = next(e for e in before.elements if e.name == "Increment")
    await session.click(ref=inc.ref)
    after = await session.observe(screenshot=True)
    assert "Count: 1" in after.text
    d = diff_observations(before, after)
    assert d.fingerprint_changed and d.text_changed and "Count: 1" in d.added_lines
    assert d.pixel_change_ratio is not None and d.pixel_change_ratio > 0


async def test_type_and_field_value(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("form.html"))
    obs = await session.observe(screenshot=False)
    email = next(e for e in obs.elements if e.name == "Email address")
    await session.type_text("a@b.co", ref=email.ref, clear=True)
    state = await session.field_value(email.ref)
    assert state is not None and state.value == "a@b.co" and not state.is_password
    await session.type_text("m", ref=email.ref)  # append
    assert (await session.field_value(email.ref)).value == "a@b.com"  # type: ignore[union-attr]
    plan = next(e for e in obs.elements if e.name == "Plan")
    await session.type_text("Pro", ref=plan.ref)
    assert (await session.field_value(plan.ref)).value == "pro"  # type: ignore[union-attr]
    obs2 = await session.observe(screenshot=False)
    pw = next(e for e in obs2.elements if e.name == "Password")
    await session.type_text("hunter2", ref=pw.ref, clear=True)
    pw_after = next(e for e in (await session.observe(screenshot=False)).elements if e.name == "Password")
    assert pw_after.value is not None and "hunter2" not in pw_after.value  # masked in observations


@pytest.mark.parametrize(
    "url", ["file:///etc/passwd", "javascript:alert(1)", "data:text/html,<b>x</b>", "chrome://version"]
)
async def test_scheme_blocking(session: BrowserSession, url: str) -> None:
    with pytest.raises(PermissionDenied):
        await session.navigate(url)


async def test_domain_blocking_including_redirects_and_links(settings: Settings, server: LocalServer) -> None:
    s = BrowserSession(settings.model_copy(update={"browser_blocked_domains": ["blocked.example"]}))
    await s.start()
    try:
        with pytest.raises(PermissionDenied):
            await s.navigate("http://blocked.example/")
        with pytest.raises(PermissionDenied):
            await s.navigate(server.url("redirect-blocked"))
        assert any("blocked.example" in u for u in s.blocked_navigations)
        await s.navigate(server.url("links.html"))
        obs = await s.observe(screenshot=False)
        link = next(e for e in obs.elements if e.name == "Blocked site")
        await s.click(ref=link.ref)
        await s.settle()
        assert s.current_url == server.url("links.html")  # navigation aborted by route guard
        obs2 = await s.observe(screenshot=False)
        assert any("blocked navigation" in w for w in obs2.warnings)
    finally:
        await s.close()


async def test_allowlist_blocks_other_domains(settings: Settings, server: LocalServer) -> None:
    s = BrowserSession(settings.model_copy(update={"browser_allowed_domains": ["example.org"]}))
    await s.start()
    try:
        with pytest.raises(PermissionDenied):
            await s.navigate(server.url("form.html"))
    finally:
        await s.close()


async def test_bad_ref_raises_element_not_found(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("form.html"))
    await session.observe(screenshot=False)
    with pytest.raises(ElementNotFound):
        await session.click(ref="e9999")
    with pytest.raises(ElementNotFound):
        await session.click(ref="button.submit")  # not a ref


async def test_extract_wait_scroll_back(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("links.html"))
    ex = await session.extract()
    assert "ordinary paragraph" in ex.text
    assert any(lk["href"].endswith("/counter.html") for lk in ex.links)
    assert ex.tables[0][1] == ["Apple", "1.00"]
    with pytest.raises(ElementNotFound):
        await session.extract("#nope")
    scoped = await session.extract("#prices")
    assert "Pear" in scoped.text and "ordinary" not in scoped.text

    await session.navigate(server.url("counter.html"))
    assert await session.wait_for(text="Bottom of page", timeout_s=2)
    assert not await session.wait_for(selector="#never", timeout_s=0.3)
    await session.scroll(dy=500)
    assert session.last_scroll and session.last_scroll["after"]["y"] > session.last_scroll["before"]["y"]
    assert await session.back() == server.url("links.html")


async def test_redirect_recorded(session: BrowserSession, server: LocalServer) -> None:
    res = await session.navigate(server.url("redirect"))
    assert res.redirected and res.final_url.endswith("/counter.html")
    assert res.redirect_chain == [server.url("redirect")]


async def test_accessibility_snapshot(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("form.html"))
    snap = await session.accessibility_snapshot()
    assert snap is not None
    nodes = parse_aria_snapshot(snap)
    assert any(n.role == "button" and n.name == "Buy now" for n in nodes)


async def test_closed_browser_detected_and_restart(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("form.html"))
    assert (await session.health())[0]
    await session.page.close()
    with pytest.raises(BackendUnavailable):
        await session.observe()
    ok, detail = await session.health()
    assert not ok and detail
    await session.restart()
    await session.navigate(server.url("counter.html"))
    assert (await session.observe(screenshot=False)).title == "Counter"


async def test_crash_detected(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("form.html"))
    session._on_crash(session.page)  # simulate Playwright's "crash" event
    with pytest.raises(BackendUnavailable):
        await session.observe()
    assert not (await session.health())[0]
    await session.restart()
    assert (await session.health())[0]


async def test_browser_process_gone(session: BrowserSession, server: LocalServer) -> None:
    await session.navigate(server.url("form.html"))
    assert session._browser is not None
    await session._browser.close()  # browser goes away underneath the session
    with pytest.raises(BackendUnavailable):
        await session.observe()
    await session.restart()
    await session.navigate(server.url("counter.html"))
    assert (await session.observe(screenshot=False)).title == "Counter"
