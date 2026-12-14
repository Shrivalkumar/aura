"""ComputerManager: owns computer sessions for the whole process.

* One lazily-started ``BrowserSession`` per task (bounded concurrency).
* One shared ``DesktopSession`` (if the host supports any desktop capability).
* ``status()`` is synchronous and cheap: it reports live sessions, the cached
  result of the last ``probe_browser()`` launch test, or — if never probed — a
  filesystem check for an installed Playwright Chromium.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import os
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.core.errors import BackendUnavailable

if TYPE_CHECKING:
    from app.computer.base import Screenshot
    from app.computer.browser.session import BrowserSession
    from app.computer.desktop.session import DesktopSession
    from app.config.settings import Settings

DEFAULT_TASK_KEY = "__default__"


def _playwright_browsers_dirs() -> list[Path]:
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env and env != "0":
        return [Path(env).expanduser()]
    dirs: list[Path] = []
    if env == "0":
        spec = importlib.util.find_spec("playwright")
        if spec and spec.origin:
            dirs.append(Path(spec.origin).parent / "driver" / "package" / ".local-browsers")
    home = Path.home()
    if sys.platform == "darwin":
        dirs.append(home / "Library" / "Caches" / "ms-playwright")
    elif sys.platform.startswith("win"):
        dirs.append(Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local")) / "ms-playwright")
    else:
        dirs.append(Path(os.environ.get("XDG_CACHE_HOME", home / ".cache")) / "ms-playwright")
    return dirs


def chromium_installed() -> tuple[bool, str]:
    if importlib.util.find_spec("playwright") is None:
        return False, "playwright package not installed"
    for d in _playwright_browsers_dirs():
        if d.is_dir():
            found = sorted(p.name for p in d.iterdir() if p.name.startswith(("chromium-", "chromium_headless_shell-")))
            if found:
                return True, f"chromium installed ({found[-1]}); launch not yet tested"
    return False, "chromium not installed (run `.venv/bin/playwright install chromium`)"


class ComputerManager:
    def __init__(
        self,
        settings: Settings,
        *,
        max_browser_sessions: int = 4,
        probe_ttl_s: float = 300.0,
        killswitch: Any = None,
    ) -> None:
        self.settings = settings
        # Engaged by the desktop failsafe corner (macOS); also makes desktop input refuse while engaged.
        self.killswitch = killswitch
        self.max_browser_sessions = max_browser_sessions
        self.probe_ttl_s = probe_ttl_s
        self._browsers: dict[str, BrowserSession] = {}
        self._task_locks: dict[str, asyncio.Lock] = {}
        self._global_lock = asyncio.Lock()
        self._desktop: DesktopSession | None = None
        self._desktop_checked = False
        self._desktop_detail = ""
        self._desktop_caps: list[str] = []
        self._desktop_info: dict[str, Any] = {}
        self._probe: tuple[float, bool, str] | None = None  # (timestamp, available, detail)

    # ------------------------------------------------------------------ browser
    @staticmethod
    def _key(task_id: str | None) -> str:
        return task_id or DEFAULT_TASK_KEY

    async def browser(self, task_id: str | None) -> BrowserSession:
        """Return the task's browser session, starting (or restarting) it if needed."""
        from app.computer.browser.session import BrowserSession

        key = self._key(task_id)
        async with self._global_lock:
            lock = self._task_locks.setdefault(key, asyncio.Lock())
        async with lock:
            session = self._browsers.get(key)
            if session is not None:
                ok, _ = await session.health()
                if ok:
                    return session
                await session.restart()  # crashed/closed: recover with a fresh context
                return session
            async with self._global_lock:
                if len(self._browsers) >= self.max_browser_sessions:
                    raise BackendUnavailable(
                        f"too many concurrent browser sessions (max {self.max_browser_sessions})",
                        details={"active_tasks": sorted(self._browsers)},
                    )
                session = BrowserSession(self.settings, session_id=key)
                self._browsers[key] = session
            try:
                await session.start()
            except Exception as exc:
                async with self._global_lock:
                    self._browsers.pop(key, None)
                if isinstance(exc, BackendUnavailable):
                    self._probe = (time.monotonic(), False, exc.message)
                raise
            self._probe = (time.monotonic(), True, "chromium launched")
            return session

    def get_browser(self, task_id: str | None) -> BrowserSession | None:
        """Existing session for a task, without starting one (sync; used by permissions_for)."""
        return self._browsers.get(self._key(task_id))

    async def release(self, task_id: str | None) -> None:
        key = self._key(task_id)
        async with self._global_lock:
            session = self._browsers.pop(key, None)
            self._task_locks.pop(key, None)
        if session is not None:
            await session.close()

    async def shutdown(self) -> None:
        async with self._global_lock:
            sessions = list(self._browsers.values())
            self._browsers.clear()
            self._task_locks.clear()
        for s in sessions:
            with contextlib.suppress(Exception):
                await s.close()
        if self._desktop is not None:
            await self._desktop.close()

    def latest_screenshot(self, task_id: str | None) -> Screenshot | None:
        session = self._browsers.get(self._key(task_id))
        return session.last_screenshot if session is not None else None

    async def probe_browser(self, *, force: bool = False) -> tuple[bool, str]:
        """Actually launch Chromium once to confirm availability (cached for ``probe_ttl_s``)."""
        if not force and self._probe and time.monotonic() - self._probe[0] < self.probe_ttl_s:
            return self._probe[1], self._probe[2]
        installed, detail = chromium_installed()
        if not installed:
            self._probe = (time.monotonic(), False, detail)
            return False, detail
        from app.computer.browser.session import BrowserSession

        session = BrowserSession(self.settings, session_id="probe")
        try:
            await session.start()
            result = (True, "chromium launch ok")
        except BackendUnavailable as exc:
            result = (False, exc.message)
        finally:
            await session.close()
        self._probe = (time.monotonic(), *result)
        return result

    # ------------------------------------------------------------------ desktop
    def desktop(self) -> DesktopSession | None:
        """The shared desktop session, or None if this host supports no desktop capability."""
        if not self._desktop_checked:
            from app.computer.desktop.session import DesktopSession

            session = DesktopSession(settings=self.settings, killswitch=self.killswitch)
            self._desktop = session if session.available else None
            self._desktop_detail = session.detail
            self._desktop_caps = sorted(session.capabilities)
            self._desktop_info = session.status_info()
            self._desktop_checked = True
        return self._desktop

    # ------------------------------------------------------------------ status
    def status(self) -> dict[str, dict[str, Any]]:
        live = len(self._browsers)
        if live:
            b_ok, b_detail = True, f"{live} active session(s)"
        elif self._probe and time.monotonic() - self._probe[0] < self.probe_ttl_s:
            b_ok, b_detail = self._probe[1], self._probe[2]
        else:
            b_ok, b_detail = chromium_installed()
        desk = self.desktop()
        if desk is not None:  # re-probe: OS permissions can be granted while AURA runs
            self._desktop_info = desk.status_info()
            self._desktop_detail = desk.detail
            self._desktop_caps = sorted(desk.capabilities)
        return {
            "browser": {
                "available": b_ok,
                "detail": b_detail,
                "active_sessions": live,
                "max_sessions": self.max_browser_sessions,
                "headless": self.settings.browser_headless,
            },
            "desktop": {
                "available": self._desktop is not None,
                "detail": self._desktop_detail,
                "capabilities": self._desktop_caps,
                **self._desktop_info,
            },
        }


__all__ = ["ComputerManager", "chromium_installed"]
