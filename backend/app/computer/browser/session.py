"""Playwright-backed browser session.

* Chromium, one **ephemeral, isolated** browser context per session (fresh
  profile in memory — never the user's real profile; downloads disabled,
  service workers blocked). Viewport 1280x800 by default.
* Every top-level navigation passes the ``NavigationGuard`` (see ``guard.py``).
* ``observe()`` tags visible interactive elements and headings with stable
  ``data-aura-ref="eN"`` attributes. Refs are unique for the lifetime of the
  session (the counter is carried across navigations), so a ref from an old
  page can never silently resolve to a different element on a new page.
* Crashes / closed browsers are detected and surfaced as ``BackendUnavailable``;
  ``restart()`` recovers.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urljoin

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from pydantic import BaseModel, Field

from app.computer.base import BBox, ComputerSession, Observation, Screenshot, UIElement
from app.computer.browser.dom_js import (
    ACTIVE_FIELD_JS,
    EXTRACT_JS,
    FIELD_VALUE_JS,
    OBSERVE_JS,
    SCROLL_JS,
)
from app.computer.browser.guard import NavigationGuard, normalize_url
from app.core.errors import (
    AuraError,
    BackendUnavailable,
    ComputerError,
    ElementNotFound,
    PermissionDenied,
    ValidationFailure,
)
from app.perception.accessibility import normalize_role
from app.perception.screenshots import image_size, png_bytes_to_b64

if TYPE_CHECKING:
    from playwright.async_api import (
        Browser,
        BrowserContext,
        Dialog,
        Frame,
        Locator,
        Page,
        Playwright,
        Request,
        Route,
    )

    from app.config.settings import Settings

_REF_RX = re.compile(r"^e\d{1,7}$")
_CLOSED_MARKERS = (
    "has been closed",
    "target closed",
    "browser closed",
    "crashed",
    "connection closed",
    "browser has disconnected",
)
MAX_TEXT_CHARS = 8000


class NavigationResult(BaseModel):
    requested_url: str
    final_url: str
    status: int | None = None
    title: str = ""
    redirected: bool = False
    redirect_chain: list[str] = Field(default_factory=list)


class ExtractResult(BaseModel):
    url: str
    selector: str | None = None
    text: str = ""
    links: list[dict[str, str]] = Field(default_factory=list)
    tables: list[list[list[str]]] = Field(default_factory=list)
    truncated: bool = False


class FieldState(BaseModel):
    tag: str
    type: str = ""
    value: str | None = None
    is_password: bool = False
    ref: str | None = None


def compute_fingerprint(url: str, title: str, text: str, elements: list[UIElement], focused: str | None) -> str:
    norm_text = " ".join(text.split())
    names = "|".join(f"{e.role}:{e.name}={e.value or ''}" for e in elements)
    raw = "\n".join([url, title, norm_text, names, focused or ""])
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


class BrowserSession(ComputerSession):
    kind: Literal["browser", "desktop"] = "browser"
    capabilities: frozenset[str] = frozenset(
        {
            "navigate",
            "click",
            "type",
            "keys",
            "scroll",
            "drag",
            "screenshot",
            "dom",
            "accessibility",
            "extract",
            "wait",
            "back",
        }
    )

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        headless: bool | None = None,
        viewport: tuple[int, int] = (1280, 800),
        session_id: str | None = None,
        nav_timeout_s: float = 30.0,
        action_timeout_s: float = 8.0,
    ) -> None:
        self.settings = settings
        self.headless = headless if headless is not None else (settings.browser_headless if settings else True)
        self.viewport = viewport
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.nav_timeout_ms = nav_timeout_s * 1000
        self.action_timeout_ms = action_timeout_s * 1000
        self.guard = NavigationGuard(
            settings.browser_allowed_domains if settings else (),
            settings.browser_blocked_domains if settings else (),
        )
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._crashed = False
        self._disconnected = False
        self._started = False
        self._start_lock = asyncio.Lock()
        self._next_ref = 1
        self._known_pages: set[int] = set()
        self.last_observation: Observation | None = None
        self.last_screenshot: Screenshot | None = None
        self.last_scroll: dict[str, Any] | None = None
        self.blocked_navigations: list[str] = []
        self.dialogs: list[str] = []
        self.warnings: list[str] = []
        self._pending_events: list[str] = []

    # ------------------------------------------------------------------ lifecycle
    @property
    def started(self) -> bool:
        return self._started

    async def start(self) -> None:
        async with self._start_lock:
            if self._started:
                return
            from playwright.async_api import async_playwright

            try:
                self._pw = await async_playwright().start()
                try:
                    self._browser = await self._pw.chromium.launch(
                        headless=self.headless, chromium_sandbox=True, args=["--no-first-run", "--disable-sync"]
                    )
                except PlaywrightError:
                    # Some hosts (containers without user namespaces) cannot run the sandbox.
                    self._browser = await self._pw.chromium.launch(
                        headless=self.headless, args=["--no-first-run", "--disable-sync"]
                    )
                    self.warnings.append("chromium OS sandbox unavailable on this host; running without it")
                self._browser.on("disconnected", self._on_disconnected)
                self._context = await self._browser.new_context(
                    viewport={"width": self.viewport[0], "height": self.viewport[1]},
                    accept_downloads=False,
                    service_workers="block",
                    locale="en-US",
                )
                self._context.set_default_timeout(self.action_timeout_ms)
                self._context.set_default_navigation_timeout(self.nav_timeout_ms)
                await self._context.route("**/*", self._route)
                self._context.on("page", self._on_new_page)
                page = await self._context.new_page()
                self._attach(page)
                self._page = page
            except AuraError:
                await self._teardown()
                raise
            except Exception as exc:
                await self._teardown()
                raise BackendUnavailable(
                    f"could not launch Chromium: {exc}",
                    details={"hint": "run `.venv/bin/playwright install chromium`"},
                ) from exc
            self._crashed = False
            self._disconnected = False
            self._started = True

    async def close(self) -> None:
        async with self._start_lock:
            await self._teardown()

    async def restart(self) -> None:
        await self.close()
        await self.start()

    async def _teardown(self) -> None:
        self._started = False
        for obj, meth in ((self._context, "close"), (self._browser, "close"), (self._pw, "stop")):
            if obj is not None:
                with contextlib.suppress(Exception):
                    await getattr(obj, meth)()
        self._context = None
        self._browser = None
        self._pw = None
        self._page = None
        self._known_pages.clear()
        self.last_observation = None

    async def health(self) -> tuple[bool, str]:
        if not self._started:
            return False, "not started"
        if self._disconnected or (self._browser is not None and not self._browser.is_connected()):
            return False, "browser disconnected"
        if self._crashed:
            return False, "page crashed"
        try:
            self._current_page()
        except BackendUnavailable as exc:
            return False, exc.message
        return True, "ok"

    # ------------------------------------------------------------------ event handlers
    def _attach(self, page: Page) -> None:
        if id(page) in self._known_pages:
            return
        self._known_pages.add(id(page))
        page.on("crash", self._on_crash)
        page.on("dialog", self._on_dialog)
        page.on("framenavigated", self._on_frame_navigated)

    def _on_new_page(self, page: Page) -> None:
        if page is self._page:
            return
        self._attach(page)
        if self._page is not None:  # popup / target=_blank: follow it
            self._pending_events.append("a new tab/popup opened and is now the active page")
        self._page = page

    def _on_crash(self, _page: Page) -> None:
        self._crashed = True

    def _on_disconnected(self, _browser: Browser) -> None:
        self._disconnected = True

    async def _on_dialog(self, dialog: Dialog) -> None:
        msg = f"{dialog.type} dialog: {dialog.message[:200]}"
        self.dialogs.append(msg)
        self._pending_events.append(f"{msg} (auto-{'accepted' if dialog.type == 'beforeunload' else 'dismissed'})")
        with contextlib.suppress(Exception):
            if dialog.type == "beforeunload":
                await dialog.accept()
            else:
                await dialog.dismiss()

    def _block(self, url: str, reason: str) -> None:
        self.blocked_navigations.append(url[:500])
        self._pending_events.append(f"blocked navigation to {url[:200]}: {reason}")

    async def _route(self, route: Route, request: Request) -> None:
        url = request.url
        try:
            if request.is_navigation_request():
                reason = self.guard.violation(url)
                if reason:
                    self._block(url, reason)
                    await route.fulfill(status=204, body="")  # 204: the page stays where it is
                    return
                # Redirect hops are not routed by Playwright, so fetch without following
                # redirects and check the Location target before handing the 3xx to the page.
                try:
                    response = await route.fetch(max_redirects=0)
                except PlaywrightError:
                    await route.continue_()  # let the browser surface the real network error
                    return
                if 300 <= response.status < 400:
                    location = response.headers.get("location", "")
                    target = urljoin(url, location) if location else ""
                    reason = self.guard.violation(target) if target else None
                    if reason:
                        self._block(target, f"redirect from {url[:120]}: {reason}")
                        await route.fulfill(status=204, body="")
                        return
                await route.fulfill(response=response)
                return
            if self.guard.subresource_blocked(url):
                await route.abort("blockedbyclient")
                return
            await route.continue_()
        except PlaywrightError:
            pass  # page/context closed while routing

    async def _on_frame_navigated(self, frame: Frame) -> None:
        """Defense in depth: leave any main-frame document that violates policy."""
        page = frame.page
        if frame != page.main_frame:
            return
        reason = self.guard.violation(frame.url)
        if reason and not frame.url.startswith(("about:", "chrome-error:")):
            self._block(frame.url, reason)
            with contextlib.suppress(PlaywrightError):
                await page.goto("about:blank")

    # ------------------------------------------------------------------ helpers
    def _current_page(self) -> Page:
        if not self._started or self._context is None:
            raise BackendUnavailable("browser session is not started", details={"hint": "call start()"})
        if self._disconnected:
            raise BackendUnavailable("browser disconnected", details={"hint": "restart the browser session"})
        if self._crashed:
            raise BackendUnavailable("browser page crashed", details={"hint": "restart the browser session"})
        if self._page is None or self._page.is_closed():
            open_pages = [p for p in self._context.pages if not p.is_closed()]
            if not open_pages:
                raise BackendUnavailable("browser page was closed", details={"hint": "restart the browser session"})
            self._page = open_pages[-1]
        return self._page

    @property
    def page(self) -> Page:
        return self._current_page()

    @property
    def current_url(self) -> str | None:
        try:
            return self._current_page().url
        except BackendUnavailable:
            return None

    def _translate(self, exc: PlaywrightError, action: str) -> AuraError:
        msg = str(exc).splitlines()[0][:300] if str(exc) else exc.__class__.__name__
        low = str(exc).lower()
        if isinstance(exc, PlaywrightTimeoutError):
            return ComputerError(f"{action} timed out: {msg}", details={"action": action})
        if "err_blocked_by_client" in low:
            return PermissionDenied(
                f"{action} blocked by navigation policy",
                details={"blocked": self.blocked_navigations[-3:], "action": action},
            )
        if any(m in low for m in _CLOSED_MARKERS):
            if "crash" in low:
                self._crashed = True
            return BackendUnavailable(f"browser unavailable during {action}: {msg}", details={"hint": "restart"})
        return ComputerError(f"{action} failed: {msg}", details={"action": action})

    @contextlib.asynccontextmanager
    async def _errors(self, action: str) -> AsyncIterator[None]:
        try:
            yield
        except AuraError:
            raise
        except PlaywrightError as exc:
            raise self._translate(exc, action) from exc

    async def _locator(self, ref: str) -> Locator:
        page = self._current_page()
        if not _REF_RX.match(ref or ""):
            raise ElementNotFound(
                f"invalid element ref {ref!r}; refs look like 'e12' and come from browser_observe",
                details={"ref": ref},
            )
        loc = page.locator(f'[data-aura-ref="{ref}"]')
        async with self._errors("resolve element"):
            count = await loc.count()
        if count == 0:
            known = self.last_observation is not None and any(e.ref == ref for e in self.last_observation.elements)
            raise ElementNotFound(
                f"element {ref} not found on the current page" + (" (stale ref)" if known else ""),
                details={
                    "ref": ref,
                    "url": page.url,
                    "reason": "stale" if known else "unknown",
                    "last_observation_url": self.last_observation.url if self.last_observation else None,
                    "hint": "Refs are invalidated by navigation or re-rendering; observe the page again.",
                },
            )
        return loc.first

    def element_info(self, ref: str) -> UIElement | None:
        """Look up an element from the last observation (no browser round-trip)."""
        if self.last_observation is None:
            return None
        return next((e for e in self.last_observation.elements if e.ref == ref), None)

    def remember_observation(self, obs: Observation) -> None:
        self.last_observation = obs

    async def settle(self, timeout_ms: float = 3000) -> None:
        """Best-effort wait for the page to become quiet after an action."""
        try:
            page = self._current_page()
        except BackendUnavailable:
            return
        with contextlib.suppress(PlaywrightError):
            await page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
        with contextlib.suppress(PlaywrightError):
            await page.wait_for_load_state("load", timeout=min(timeout_ms, 1500))
        await asyncio.sleep(0.1)

    # ------------------------------------------------------------------ perception
    async def observe(self, *, screenshot: bool = True, max_elements: int = 150) -> Observation:
        page = self._current_page()
        args = {
            "startRef": self._next_ref,
            "maxElements": max(1, max_elements),
            "maxCandidates": 3000,
            "maxHashText": 100_000,
        }
        data: dict[str, Any] | None = None
        for attempt in range(2):
            try:
                data = await page.evaluate(OBSERVE_JS, args)
                break
            except PlaywrightError as exc:
                low = str(exc).lower()
                if attempt == 0 and ("execution context was destroyed" in low or "navigat" in low):
                    with contextlib.suppress(PlaywrightError):
                        await page.wait_for_load_state("domcontentloaded", timeout=5000)
                    continue
                raise self._translate(exc, "observe") from exc
        assert data is not None
        self._next_ref = max(self._next_ref, int(data.get("next_ref", self._next_ref)))
        elements: list[UIElement] = []
        for raw in data.get("elements", []):
            bbox = raw.get("bbox")
            elements.append(
                UIElement(
                    ref=raw["ref"],
                    role=normalize_role(raw.get("role")),
                    name=raw.get("name") or "",
                    value=raw.get("value"),
                    bbox=BBox(**bbox) if bbox else None,
                    source="dom",
                    interactive=bool(raw.get("interactive")),
                    attributes={k: str(v) for k, v in (raw.get("attributes") or {}).items()},
                )
            )
        full_text: str = data.get("text") or ""
        url: str = data.get("url") or page.url
        title: str = data.get("title") or ""
        shot = await self.screenshot() if screenshot else None
        warnings = list(self._pending_events)
        self._pending_events.clear()
        if data.get("truncated"):
            warnings.append(
                f"element list truncated to {len(elements)} of {data.get('total_candidates')} (viewport first)"
            )
        text = full_text if len(full_text) <= MAX_TEXT_CHARS else full_text[:MAX_TEXT_CHARS] + "\n...[truncated]"
        obs = Observation(
            source="browser",
            url=url,
            title=title,
            elements=elements,
            text=text,
            screenshot=shot,
            fingerprint=compute_fingerprint(url, title, full_text, elements, data.get("focused")),
            perception_layers=["dom", "accessibility"],
            warnings=warnings,
        )
        self.last_scroll = data.get("scroll")
        self.last_observation = obs
        return obs

    async def screenshot(self, *, full_page: bool = False) -> Screenshot:
        page = self._current_page()
        async with self._errors("screenshot"):
            png = await page.screenshot(type="png", full_page=full_page, animations="disabled")
        b64 = png_bytes_to_b64(png)
        w, h = image_size(b64)
        shot = Screenshot(png_b64=b64, width=w, height=h, source="browser")
        self.last_screenshot = shot
        return shot

    async def accessibility_snapshot(self) -> str | None:
        """Playwright ARIA snapshot (YAML-like) of the page body, or None if unsupported."""
        page = self._current_page()
        loc = page.locator("body")
        if not hasattr(loc, "aria_snapshot"):
            return None
        async with self._errors("accessibility snapshot"):
            snap: str = await loc.aria_snapshot(timeout=self.action_timeout_ms)
        return snap

    async def field_value(self, ref: str | None = None) -> FieldState | None:
        """Current value of a form field (by ref, or the focused element)."""
        page = self._current_page()
        async with self._errors("read field"):
            if ref:
                loc = await self._locator(ref)
                data = await loc.evaluate(FIELD_VALUE_JS)
                data["ref"] = ref
            else:
                data = await page.evaluate(ACTIVE_FIELD_JS)
        return FieldState(**data) if data else None

    async def scroll_position(self) -> dict[str, float]:
        page = self._current_page()
        async with self._errors("scroll position"):
            pos: dict[str, float] = await page.evaluate("() => ({x: window.scrollX, y: window.scrollY})")
        return pos

    # ------------------------------------------------------------------ actions
    async def navigate(self, url: str) -> NavigationResult:
        target = normalize_url(url)
        self.guard.check(target)
        page = self._current_page()
        blocked_before = len(self.blocked_navigations)
        try:
            async with self._errors("navigate"):
                resp = await page.goto(target, wait_until="domcontentloaded", timeout=self.nav_timeout_ms)
        except AuraError as exc:
            if len(self.blocked_navigations) > blocked_before and not isinstance(exc, PermissionDenied):
                raise PermissionDenied(
                    "navigation blocked by policy", details={"blocked": self.blocked_navigations[blocked_before:]}
                ) from exc
            raise
        if len(self.blocked_navigations) > blocked_before:
            raise PermissionDenied(
                "navigation blocked by policy", details={"blocked": self.blocked_navigations[blocked_before:]}
            )
        chain: list[str] = []
        if resp is not None:
            req = resp.request.redirected_from
            while req is not None:
                chain.insert(0, req.url)
                req = req.redirected_from
        final = page.url
        reason = self.guard.violation(final)
        if reason:  # defense in depth: route handler should already have aborted this
            with contextlib.suppress(PlaywrightError):
                await page.goto("about:blank")
            raise PermissionDenied(f"navigation blocked after redirect: {reason}", details={"url": final[:500]})
        title = ""
        with contextlib.suppress(PlaywrightError):
            title = await page.title()
        return NavigationResult(
            requested_url=target,
            final_url=final,
            status=resp.status if resp is not None else None,
            title=title,
            redirected=bool(chain) or final.rstrip("/") != target.rstrip("/"),
            redirect_chain=chain,
        )

    async def back(self) -> str | None:
        """Go back in history. Returns the new URL, or None if there was no history entry."""
        page = self._current_page()
        async with self._errors("back"):
            resp = await page.go_back(wait_until="domcontentloaded", timeout=self.nav_timeout_ms)
        if resp is None and page.url == "about:blank":
            return None
        return page.url

    async def click(
        self,
        *,
        ref: str | None = None,
        x: float | None = None,
        y: float | None = None,
        button: Literal["left", "right", "middle"] = "left",
        double: bool = False,
    ) -> None:
        page = self._current_page()
        clicks = 2 if double else 1
        if ref:
            loc = await self._locator(ref)
            async with self._errors(f"click {ref}"):
                await loc.click(button=button, click_count=clicks, timeout=self.action_timeout_ms)
            return
        if x is None or y is None:
            raise ValidationFailure("click requires either ref or both x and y")
        self._check_xy(x, y)
        async with self._errors("click"):
            await page.mouse.click(x, y, button=button, click_count=clicks)

    def _check_xy(self, x: float, y: float) -> None:
        w, h = self.viewport
        if not (0 <= x <= w and 0 <= y <= h):
            raise ValidationFailure(f"coordinates ({x}, {y}) are outside the {w}x{h} viewport")

    async def type_text(self, text: str, *, ref: str | None = None, clear: bool = False, submit: bool = False) -> None:
        page = self._current_page()
        if ref:
            loc = await self._locator(ref)
            async with self._errors(f"type into {ref}"):
                tag = await loc.evaluate("el => el.tagName.toLowerCase()")
                if tag == "select":
                    try:
                        await loc.select_option(label=text, timeout=self.action_timeout_ms)
                    except PlaywrightError:
                        await loc.select_option(value=text, timeout=self.action_timeout_ms)
                elif clear:
                    await loc.fill(text, timeout=self.action_timeout_ms)
                else:
                    await loc.focus(timeout=self.action_timeout_ms)
                    await loc.press("End")
                    await page.keyboard.type(text)
                if submit:
                    await loc.press("Enter")
            return
        async with self._errors("type"):
            if clear:
                await page.keyboard.press("ControlOrMeta+A")
                await page.keyboard.press("Delete")
            await page.keyboard.type(text)
            if submit:
                await page.keyboard.press("Enter")

    async def press_keys(self, keys: str) -> None:
        keys = keys.strip()
        if not keys or len(keys) > 64:
            raise ValidationFailure("keys must be a single key or chord like 'Enter' or 'Control+A'")
        page = self._current_page()
        async with self._errors(f"press {keys}"):
            await page.keyboard.press(keys)

    async def scroll(self, *, dx: float = 0, dy: float = 600, ref: str | None = None) -> None:
        page = self._current_page()
        if ref:
            await self._locator(ref)
        async with self._errors("scroll"):
            result = await page.evaluate(SCROLL_JS, {"dx": dx, "dy": dy, "ref": ref})
        if result is None:
            raise ElementNotFound(f"element {ref} not found for scrolling", details={"ref": ref})
        self.last_scroll = result

    async def drag(
        self,
        *,
        from_ref: str | None = None,
        to_ref: str | None = None,
        from_xy: tuple[float, float] | None = None,
        to_xy: tuple[float, float] | None = None,
    ) -> None:
        page = self._current_page()
        if from_ref and to_ref:
            src = await self._locator(from_ref)
            dst = await self._locator(to_ref)
            async with self._errors("drag"):
                await src.drag_to(dst, timeout=self.action_timeout_ms)
            return
        start = from_xy
        end = to_xy
        if from_ref:
            box = await (await self._locator(from_ref)).bounding_box()
            start = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2) if box else None
        if to_ref:
            box = await (await self._locator(to_ref)).bounding_box()
            end = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2) if box else None
        if start is None or end is None:
            raise ValidationFailure("drag requires a source and a destination (refs or coordinates)")
        self._check_xy(*start)
        self._check_xy(*end)
        async with self._errors("drag"):
            await page.mouse.move(*start)
            await page.mouse.down()
            await page.mouse.move(*end, steps=12)
            await page.mouse.up()

    async def wait_for(self, *, text: str | None = None, selector: str | None = None, timeout_s: float = 10.0) -> bool:
        """Wait until text or a CSS selector is visible. Returns False on timeout."""
        if not text and not selector:
            raise ValidationFailure("wait_for requires text or selector")
        page = self._current_page()
        timeout_ms = max(0.1, min(timeout_s, 60.0)) * 1000
        try:
            if selector:
                await page.wait_for_selector(selector, state="visible", timeout=timeout_ms)
            if text:
                await page.get_by_text(text).first.wait_for(state="visible", timeout=timeout_ms)
        except PlaywrightTimeoutError:
            return False
        except PlaywrightError as exc:
            if "selector" in str(exc).lower() and "parse" in str(exc).lower():
                raise ValidationFailure(f"invalid selector: {selector}") from exc
            raise self._translate(exc, "wait_for") from exc
        return True

    async def extract(
        self,
        selector: str | None = None,
        *,
        max_chars: int = 20_000,
        max_links: int = 100,
        max_tables: int = 5,
        max_rows: int = 50,
    ) -> ExtractResult:
        page = self._current_page()
        args = {
            "selector": selector,
            "maxChars": max_chars + 1,
            "maxLinks": max_links,
            "maxTables": max_tables,
            "maxRows": max_rows,
        }
        try:
            data = await page.evaluate(EXTRACT_JS, args)
        except PlaywrightError as exc:
            if selector and ("selector" in str(exc).lower() or "syntaxerror" in str(exc).lower()):
                raise ValidationFailure(f"invalid CSS selector: {selector}") from exc
            raise self._translate(exc, "extract") from exc
        if data is None:
            raise ElementNotFound(f"no element matches selector {selector!r}", details={"selector": selector})
        text: str = data.get("text") or ""
        truncated = len(text) > max_chars
        return ExtractResult(
            url=page.url,
            selector=selector,
            text=text[:max_chars],
            links=data.get("links") or [],
            tables=data.get("tables") or [],
            truncated=truncated,
        )

    async def evaluate_search_results(self, js: str) -> Any:
        """Evaluate a read-only extraction script on the current page (used by browser_search)."""
        page = self._current_page()
        async with self._errors("extract results"):
            return await page.evaluate(js)


__all__ = ["BrowserSession", "ExtractResult", "FieldState", "NavigationResult", "compute_fingerprint"]
