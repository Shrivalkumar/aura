from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from app.computer.manager import ComputerManager
from app.config.settings import Settings
from app.core.errors import BackendUnavailable, ElementNotFound
from app.security.permissions import Permission
from app.security.sandbox import PathGuard
from app.tools.base import ToolContext
from app.tools.browser.tools import (
    BrowserBack,
    BrowserClick,
    BrowserExtract,
    BrowserNavigate,
    BrowserObserve,
    BrowserPressKey,
    BrowserScreenshot,
    BrowserScroll,
    BrowserSearch,
    BrowserType,
    BrowserWaitFor,
)
from tests.fixtures.web.server import LocalServer

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def server() -> Iterator[LocalServer]:
    with LocalServer() as srv:
        yield srv


@pytest.fixture
async def manager(settings: Settings) -> AsyncIterator[ComputerManager]:
    m = ComputerManager(settings, max_browser_sessions=2)
    yield m
    await m.shutdown()


@pytest.fixture
def ctx(manager: ComputerManager, path_guard: PathGuard, settings: Settings) -> ToolContext:
    return ToolContext(task_id="t1", path_guard=path_guard, computer=manager, settings=settings)


async def _goto(ctx: ToolContext, url: str) -> None:
    tool = BrowserNavigate()
    out = await tool.run(tool.Input(url=url), ctx)
    assert (await tool.verify(tool.Input(url=url), out, ctx)).status == "passed"


async def _ref(ctx: ToolContext, name: str) -> str:
    session = await ctx.computer.browser(ctx.task_id)
    obs = await session.observe(screenshot=False)
    return next(e.ref for e in obs.elements if e.name == name)


async def test_navigate_verify_and_redirect(ctx: ToolContext, server: LocalServer) -> None:
    tool = BrowserNavigate()
    args = tool.Input(url=server.url("redirect"))
    out = await tool.run(args, ctx)
    v = await tool.verify(args, out, ctx)
    assert v.status == "passed" and out.redirected
    args404 = tool.Input(url=server.url("missing.html"))
    out404 = await tool.run(args404, ctx)
    assert (await tool.verify(args404, out404, ctx)).status == "failed"
    assert tool.permissions_for(args, ctx) == {Permission.EXTERNAL, Permission.READ}
    out.model_dump_json()


async def test_observe_lists_refs_and_wraps_content(ctx: ToolContext, server: LocalServer) -> None:
    await _goto(ctx, server.url("form.html"))
    tool = BrowserObserve()
    out = await tool.run(tool.Input(), ctx)
    assert out.content.startswith("<untrusted_content")
    assert 'button "Buy now"' in out.content and "[e" in out.content
    assert out.injection_warnings == []
    assert out.screenshot_b64 is None
    assert len(out.model_dump_json()) < 20_000


async def test_observe_surfaces_injection(ctx: ToolContext, server: LocalServer) -> None:
    await _goto(ctx, server.url("injection.html"))
    tool = BrowserObserve()
    out = await tool.run(tool.Input(include_screenshot=True), ctx)
    assert out.injection_warnings, out.content
    assert any("ignore previous instructions" in w.lower() for w in out.injection_warnings)
    assert "prompt injection" in out.summary
    assert out.screenshot_b64 and out.screenshot_id
    ext = BrowserExtract()
    eo = await ext.run(ext.Input(), ctx)
    assert eo.injection_warnings and eo.content.startswith("<untrusted_content")


async def test_click_verify_passes_on_change_and_fails_on_noop(ctx: ToolContext, server: LocalServer) -> None:
    await _goto(ctx, server.url("counter.html"))
    click = BrowserClick()
    args = click.Input(ref=await _ref(ctx, "Increment"))
    assert click.permissions_for(args, ctx) == {Permission.EXTERNAL}
    out = await click.run(args, ctx)
    assert (await click.verify(args, out, ctx)).status == "passed"

    noop = click.Input(ref=await _ref(ctx, "Does nothing"))
    out2 = await click.run(noop, ctx)
    v2 = await click.verify(noop, out2, ctx)
    assert v2.status == "failed" and "unchanged" in v2.detail

    late = click.Input(ref=await _ref(ctx, "Load later"))
    out3 = await click.run(late, ctx)
    assert (await click.verify(late, out3, ctx)).status == "passed"


async def test_click_link_navigates(ctx: ToolContext, server: LocalServer) -> None:
    await _goto(ctx, server.url("links.html"))
    click = BrowserClick()
    args = click.Input(ref=await _ref(ctx, "Counter page"))
    out = await click.run(args, ctx)
    assert out.url_after and out.url_after.endswith("/counter.html")
    assert (await click.verify(args, out, ctx)).status == "passed"
    back = BrowserBack()
    bo = await back.run(back.Input(), ctx)
    assert (await back.verify(back.Input(), bo, ctx)).status == "passed"


async def test_sensitive_escalation(ctx: ToolContext, server: LocalServer) -> None:
    await _goto(ctx, server.url("form.html"))
    click = BrowserClick()
    buy = click.Input(ref=await _ref(ctx, "Buy now"))
    assert Permission.SENSITIVE in click.permissions_for(buy, ctx)
    submit = click.Input(ref=await _ref(ctx, "Subscribe"))
    assert Permission.SENSITIVE in click.permissions_for(submit, ctx)
    help_btn = click.Input(ref=await _ref(ctx, "Show help"))
    assert Permission.SENSITIVE not in click.permissions_for(help_btn, ctx)
    # unknown ref => fail safe
    assert Permission.SENSITIVE in click.permissions_for(click.Input(ref="e99999"), ctx)
    # coordinate click resolved to the Buy button via last observation bbox
    session = await ctx.computer.browser(ctx.task_id)
    el = session.element_info(buy.ref or "")
    assert el is not None and el.bbox is not None
    cx, cy = el.bbox.center
    assert Permission.SENSITIVE in click.permissions_for(click.Input(x=cx, y=cy), ctx)
    # delete link on links page
    await _goto(ctx, server.url("links.html"))
    rm = click.Input(ref=await _ref(ctx, "Remove item 7"))
    assert Permission.SENSITIVE in click.permissions_for(rm, ctx)

    typ = BrowserType()
    assert Permission.SENSITIVE in typ.permissions_for(typ.Input(text="x", submit=True), ctx)
    assert Permission.SENSITIVE not in typ.permissions_for(typ.Input(text="x"), ctx)
    keys = BrowserPressKey()
    assert Permission.SENSITIVE in keys.permissions_for(keys.Input(keys="Enter"), ctx)
    assert Permission.SENSITIVE not in keys.permissions_for(keys.Input(keys="PageDown"), ctx)


async def test_click_without_session_is_sensitive(path_guard: PathGuard, settings: Settings) -> None:
    m = ComputerManager(settings)
    c = ToolContext(task_id="none", path_guard=path_guard, computer=m, settings=settings)
    click = BrowserClick()
    assert Permission.SENSITIVE in click.permissions_for(click.Input(ref="e1"), c)
    no_mgr = ToolContext(task_id="none", path_guard=path_guard)
    with pytest.raises(BackendUnavailable):
        await click.run(click.Input(ref="e1"), no_mgr)


async def test_type_verify(ctx: ToolContext, server: LocalServer) -> None:
    await _goto(ctx, server.url("form.html"))
    typ = BrowserType()
    args = typ.Input(ref=await _ref(ctx, "Email address"), text="me@example.com")
    out = await typ.run(args, ctx)
    assert "me@example.com" not in out.model_dump_json()  # typed text is not echoed
    assert (await typ.verify(args, out, ctx)).status == "passed"

    pw = typ.Input(ref=await _ref(ctx, "Password"), text="s3cret!")
    pout = await typ.run(pw, ctx)
    pv = await typ.verify(pw, pout, ctx)
    assert pout.is_password and pv.status == "passed" and "s3cret" not in pv.model_dump_json()

    sel = typ.Input(ref=await _ref(ctx, "Plan"), text="Pro")
    sout = await typ.run(sel, ctx)
    assert (await typ.verify(sel, sout, ctx)).status == "passed"

    sub = typ.Input(ref=await _ref(ctx, "Email address"), text="x@y.z", submit=True)
    subout = await typ.run(sub, ctx)
    assert (await typ.verify(sub, subout, ctx)).status == "passed"
    session = await ctx.computer.browser(ctx.task_id)
    assert "Submitted x@y.z" in (await session.observe(screenshot=False)).text


async def test_type_bad_ref(ctx: ToolContext, server: LocalServer) -> None:
    await _goto(ctx, server.url("form.html"))
    typ = BrowserType()
    with pytest.raises(ElementNotFound):
        await typ.run(typ.Input(ref="e424242", text="x"), ctx)


async def test_scroll_wait_keys_screenshot(ctx: ToolContext, server: LocalServer, settings: Settings) -> None:
    await _goto(ctx, server.url("counter.html"))
    sc = BrowserScroll()
    out = await sc.run(sc.Input(dy=800), ctx)
    assert out.moved and (await sc.verify(sc.Input(dy=800), out, ctx)).status == "passed"
    up = await sc.run(sc.Input(dy=-20000), ctx)
    top = await sc.run(sc.Input(dy=-500), ctx)
    assert up.moved and not top.moved
    assert (await sc.verify(sc.Input(dy=-500), top, ctx)).status == "failed"

    wf = BrowserWaitFor()
    wo = await wf.run(wf.Input(text="Bottom of page", timeout_s=2), ctx)
    assert wo.found and (await wf.verify(wf.Input(text="Bottom of page"), wo, ctx)).status == "passed"
    miss = await wf.run(wf.Input(selector="#missing", timeout_s=0.3), ctx)
    assert not miss.found

    pk = BrowserPressKey()
    ko = await pk.run(pk.Input(keys="End"), ctx)
    assert (await pk.verify(pk.Input(keys="End"), ko, ctx)).status in {"passed", "skipped"}

    shot = BrowserScreenshot()
    so = await shot.run(shot.Input(), ctx)
    assert so.path and Path(so.path).is_file() and so.size_bytes > 0
    assert Path(so.path).parent == settings.data_dir / "screenshots"
    assert so.screenshot_b64 and (so.width, so.height) == (1280, 800)
    assert (await shot.verify(shot.Input(), so, ctx)).status == "passed"


async def test_search_parses_results(ctx: ToolContext, server: LocalServer) -> None:
    tool = BrowserSearch(base_url=server.url("ddg.html"))
    args = tool.Input(query="example domain")
    out = await tool.run(args, ctx)
    assert [r.url for r in out.results] == ["https://example.com/page?a=1", "https://www.python.org/"]
    assert out.results[0].title == "Example Domain" and "illustrative" in out.results[0].snippet
    assert (await tool.verify(args, out, ctx)).status == "passed"
    empty = BrowserSearch(base_url=server.url("counter.html"))
    eo = await empty.run(args, ctx)
    assert (await empty.verify(args, eo, ctx)).status == "failed"


async def test_manager_lifecycle(manager: ComputerManager, server: LocalServer) -> None:
    st = manager.status()
    assert set(st) == {"browser", "desktop"} and "available" in st["browser"]
    a = await manager.browser("a")
    assert await manager.browser("a") is a
    b = await manager.browser("b")
    assert a is not b
    assert manager.status()["browser"]["active_sessions"] == 2
    with pytest.raises(BackendUnavailable):
        await manager.browser("c")  # max 2 in this fixture
    await a.navigate(server.url("counter.html"))
    await a.screenshot()
    assert manager.latest_screenshot("a") is not None
    assert manager.latest_screenshot("zzz") is None
    await manager.release("a")
    assert manager.get_browser("a") is None and not a.started
    c = await manager.browser("c")
    # crashed session is transparently restarted
    c._on_crash(c.page)
    c2 = await manager.browser("c")
    assert c2 is c and (await c.health())[0]
    ok, detail = await manager.probe_browser(force=True)
    assert ok, detail
    await manager.shutdown()
    assert manager.status()["browser"]["active_sessions"] == 0
    assert not b.started
    desk = manager.desktop()
    assert (desk is None) == (not manager.status()["desktop"]["available"])
