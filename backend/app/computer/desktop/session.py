"""Desktop session: honest, host-dependent capabilities.

* **macOS** (with the ``macos`` extra / pyobjc): see ``macos.py``. Screenshots need the
  Screen Recording permission, the accessibility element tree needs Accessibility, and
  input (Quartz CGEvent click/type/keys/scroll/drag, opening apps) additionally needs the
  operator opt-in ``AURA_DESKTOP_HOST_CONTROL=true`` (or ``AURA_SANDBOXED=true``). Missing
  permissions are reported precisely and the capability is not advertised.
  Without pyobjc: ``mss`` screenshot + frontmost app name via ``osascript`` (read-only).
* **Linux X11**: ``mss`` screenshots; input via ``xdotool`` when ``DISPLAY`` is set.
* **Windows**: screenshot only.

All subprocesses are spawned with an argv list (never a shell) and a timeout.
Coordinates are in pixels of the screenshot the model saw (``Observation.display``
describes the mapping; on macOS they are converted to points for input events).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib.util
import os
import shutil
import sys
from typing import Any, Literal

from PIL import Image

from app.computer.base import ComputerSession, Observation, Screenshot, UIElement
from app.computer.desktop.macos import (
    INPUT_CAPS,
    AppInfo,
    KillSwitchLike,
    MacDesktop,
    MacHost,
    PyObjCHost,
    pyobjc_available,
    responsible_app,
)
from app.core.errors import (
    BackendUnavailable,
    ComputerCapabilityUnsupported,
    ElementNotFound,
    ValidationFailure,
)
from app.perception.screenshots import decode_png, downscale, encode_png

_SUBPROCESS_TIMEOUT_S = 5.0


def detect_capabilities(platform: str | None = None, env: dict[str, str] | None = None) -> tuple[frozenset[str], str]:
    """Return (capabilities, human-readable detail) for this host. Never fakes support."""
    platform = platform or sys.platform
    env = dict(os.environ) if env is None else env
    caps: set[str] = set()
    notes: list[str] = []
    has_mss = importlib.util.find_spec("mss") is not None
    if platform.startswith("linux"):
        if not env.get("DISPLAY"):
            notes.append("no X11 DISPLAY (headless or Wayland-only): desktop unavailable")
        else:
            if has_mss:
                caps.add("screenshot")
            else:
                notes.append("mss not installed: no screenshots")
            if shutil.which("xdotool"):
                caps |= INPUT_CAPS | {"active_window", "windows"}
            else:
                notes.append("xdotool not found: input control unavailable")
    elif platform == "darwin":
        if has_mss:
            caps.add("screenshot")
            notes.append("screenshots need macOS Screen Recording permission")
        else:
            notes.append("mss not installed: no screenshots")
        if shutil.which("osascript"):
            caps.add("active_window")
        notes.append(
            "macOS input control and accessibility need the macos extra (pip install -e '.[macos]'); "
            "screenshot/read-only until then"
        )
    elif platform.startswith("win"):
        if has_mss:
            caps.add("screenshot")
        notes.append("input control not implemented on Windows (screenshot only)")
    else:
        notes.append(f"unsupported platform {platform}")
    detail = "; ".join(notes) if notes else "full support"
    return frozenset(caps), detail


async def _run(argv: list[str], *, timeout: float = _SUBPROCESS_TIMEOUT_S) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, stdin=asyncio.subprocess.DEVNULL
        )
    except (FileNotFoundError, PermissionError) as exc:
        raise BackendUnavailable(f"{argv[0]} unavailable: {exc}") from exc
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except BaseException as exc:
        # Timeout or cancellation (e.g. shutdown): kill AND reap the child so its transport is closed
        # while the event loop is still alive (otherwise "Event loop is closed" at GC time).
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=2.0)
        if isinstance(exc, TimeoutError):
            raise BackendUnavailable(f"{argv[0]} timed out") from exc
        raise
    if proc.returncode != 0:
        raise BackendUnavailable(
            f"{argv[0]} failed (exit {proc.returncode})", details={"stderr": err.decode(errors="replace")[:300]}
        )
    return out.decode(errors="replace").strip()


_KEY_MAP = {
    "control": "ctrl",
    "ctrl": "ctrl",
    "meta": "super",
    "cmd": "super",
    "command": "super",
    "alt": "alt",
    "option": "alt",
    "shift": "shift",
    "enter": "Return",
    "return": "Return",
    "escape": "Escape",
    "esc": "Escape",
    "tab": "Tab",
    "backspace": "BackSpace",
    "delete": "Delete",
    "space": "space",
    "arrowup": "Up",
    "arrowdown": "Down",
    "arrowleft": "Left",
    "arrowright": "Right",
    "pageup": "Prior",
    "pagedown": "Next",
    "home": "Home",
    "end": "End",
}


def to_xdotool_keys(keys: str) -> str:
    """'Control+Shift+T' -> 'ctrl+shift+T'; 'Enter' -> 'Return'."""
    parts = [p.strip() for p in keys.split("+") if p.strip()]
    if not parts:
        raise ValidationFailure("empty key chord")
    out = []
    for p in parts:
        mapped = _KEY_MAP.get(p.lower())
        if mapped is None:
            if not all(c.isalnum() or c in "_" for c in p):
                raise ValidationFailure(f"unsupported key: {p!r}")
            mapped = p
        out.append(mapped)
    return "+".join(out)


class DesktopSession(ComputerSession):
    kind: Literal["browser", "desktop"] = "desktop"

    def __init__(
        self,
        *,
        max_screenshot_side: int | None = None,
        settings: Any = None,
        killswitch: KillSwitchLike | None = None,
        mac_host: MacHost | None = None,
        platform: str | None = None,
    ) -> None:
        self.platform = platform or sys.platform
        self.max_screenshot_side = max_screenshot_side
        self.last_observation: Observation | None = None
        self.last_screenshot: Screenshot | None = None
        self.host_control = bool(getattr(settings, "desktop_host_control", False))
        self.sandboxed = bool(getattr(settings, "sandboxed", False))
        self.mac: MacDesktop | None = None
        self._init_error: str | None = None
        if self.platform == "darwin" and (mac_host is not None or pyobjc_available()):
            try:
                host: MacHost = mac_host if mac_host is not None else PyObjCHost()
                self.mac = MacDesktop(
                    host,
                    host_control=self.host_control,
                    sandboxed=self.sandboxed,
                    killswitch=killswitch,
                    max_screenshot_side=max_screenshot_side,
                    responsible=responsible_app() if mac_host is None else None,
                )
            except Exception as exc:  # pyobjc present but broken: degrade to the read-only path
                self._init_error = f"macOS backend failed to load: {type(exc).__name__}: {exc}"
        self.capabilities: frozenset[str] = frozenset()
        self.detail = ""
        self.refresh_capabilities()

    def refresh_capabilities(self) -> frozenset[str]:
        """Re-probe OS permissions (cheap) so a permission granted at runtime is picked up honestly."""
        if self.mac is not None:
            self.mac.probe_permissions()
            caps, notes = self.mac.capabilities()
            self.capabilities = caps
            self.detail = "; ".join(notes) if notes else "full macOS desktop control (host control enabled)"
        else:
            caps, detail = detect_capabilities(self.platform)
            self.capabilities = caps
            self.detail = f"{self._init_error}; {detail}" if self._init_error else detail
        return self.capabilities

    @property
    def available(self) -> bool:
        return bool(self.capabilities)

    async def start(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def health(self) -> tuple[bool, str]:
        self.refresh_capabilities()
        return self.available, self.detail

    def status_info(self) -> dict[str, Any]:
        """Platform/permission detail for ``/api/system/status``."""
        self.refresh_capabilities()
        info: dict[str, Any] = {"platform": self.platform, "host_control": self.host_control}
        if self.mac is not None:
            info.update(self.mac.status())
        return info

    def _require(self, cap: str) -> None:
        if cap in self.capabilities:
            return
        self.refresh_capabilities()
        if cap in self.capabilities:
            return
        if self.mac is not None:
            raise self.mac.unsupported(cap)
        raise ComputerCapabilityUnsupported(
            f"desktop '{cap}' is not available on this host", details={"detail": self.detail}
        )

    # ------------------------------------------------------------------ safety-relevant introspection (sync)
    def frontmost(self) -> AppInfo | None:
        """Frontmost application (live on macOS; last observed window name elsewhere)."""
        if self.mac is not None:
            return self.mac.frontmost()
        name = self.last_observation.active_app if self.last_observation else None
        return AppInfo(name=name) if name else None

    def element_info(self, ref: str) -> UIElement | None:
        if self.last_observation is None:
            return None
        return next((e for e in self.last_observation.elements if e.ref == ref), None)

    def hit_test(self, x: float, y: float) -> UIElement | None:
        """Element at a screenshot-space point: live accessibility hit-test (macOS) or None."""
        if self.mac is not None:
            return self.mac.hit_test(x, y)
        return None

    def focused_element(self) -> UIElement | None:
        return self.mac.focused_element() if self.mac is not None else None

    def front_window_title(self, app: AppInfo | None = None) -> str:
        if self.mac is not None:
            return self.mac.front_window_title(app if app is not None else self.mac.frontmost())
        return self.last_observation.windows[0] if self.last_observation and self.last_observation.windows else ""

    async def digest(self) -> str:
        """State hash for before/after verification that does not invalidate the model's element refs."""
        if self.mac is not None:
            return await asyncio.to_thread(self.mac.state_digest)
        saved = self.last_observation
        try:
            return (await self.observe(screenshot="screenshot" in self.capabilities)).fingerprint
        finally:
            self.last_observation = saved

    # ------------------------------------------------------------------ perception
    def _grab(self) -> Image.Image:
        import mss

        try:
            factory = getattr(mss, "MSS", None) or mss.mss
            with factory() as sct:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                raw = sct.grab(mon)
                return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except Exception as exc:
            raise BackendUnavailable(f"desktop screenshot failed: {exc}") from exc

    async def screenshot(self) -> Screenshot:
        self._require("screenshot")
        if self.mac is not None:
            shot = await asyncio.to_thread(self.mac.capture)
            self.last_screenshot = shot
            return shot
        img = await asyncio.to_thread(self._grab)
        if self.max_screenshot_side:
            img = downscale(img, self.max_screenshot_side)
        shot = Screenshot(png_b64=encode_png(img), width=img.width, height=img.height, source="desktop")
        self.last_screenshot = shot
        return shot

    async def active_window(self) -> str | None:
        if "active_window" not in self.capabilities:
            return None
        if self.mac is not None:
            app = await asyncio.to_thread(self.mac.frontmost)
            return app.name if app else None
        try:
            if sys.platform == "darwin":
                return await _run(
                    [
                        "osascript",
                        "-e",
                        'tell application "System Events" to get name of first application process '
                        "whose frontmost is true",
                    ]
                )
            return await _run(["xdotool", "getactivewindow", "getwindowname"])
        except BackendUnavailable:
            return None

    async def list_windows(self, limit: int = 30) -> list[str]:
        if "windows" not in self.capabilities:
            return []
        if self.mac is not None:
            wins = await asyncio.to_thread(self.mac.host.windows, limit)
            return [f"{w.owner}: {w.title}"[:120] if w.title else w.owner[:120] for w in wins]
        try:
            ids = (await _run(["xdotool", "search", "--onlyvisible", "--name", "."])).split()
        except BackendUnavailable:
            return []
        names: list[str] = []
        for wid in ids[:limit]:
            if not wid.isdigit():
                continue
            with contextlib.suppress(BackendUnavailable):
                name = await _run(["xdotool", "getwindowname", wid], timeout=2)
                if name:
                    names.append(name[:120])
        return names

    async def observe(self, *, screenshot: bool = True, max_elements: int = 150) -> Observation:
        if self.mac is not None:
            caps = self.refresh_capabilities()
            mobs = await self.mac.observe(screenshot=screenshot, max_elements=max_elements, caps=caps)
            if mobs.screenshot is not None:
                self.last_screenshot = mobs.screenshot
            self.last_observation = mobs
            return mobs
        warnings: list[str] = []
        shot: Screenshot | None = None
        if "screenshot" in self.capabilities:
            shot = await self.screenshot()
            if sys.platform == "darwin":
                warnings.append("if the screenshot shows only the wallpaper, grant Screen Recording permission")
        else:
            warnings.append(f"no desktop screenshot: {self.detail}")
        active = await self.active_window()
        windows = await self.list_windows()
        h = hashlib.sha256()
        h.update((active or "").encode())
        h.update("|".join(windows).encode())
        if shot is not None:
            small = downscale(decode_png(shot.png_b64).convert("L"), 128)
            h.update(bytes(b // 16 for b in small.tobytes()))  # coarse quantization tolerates noise
        obs = Observation(
            source="desktop",
            active_app=active,
            windows=windows,
            screenshot=shot,
            fingerprint=h.hexdigest(),
            perception_layers=["screenshot"] if shot else [],
            warnings=warnings,
        )
        self.last_observation = obs
        return obs

    def remember_observation(self, obs: Observation) -> None:
        self.last_observation = obs
        if self.mac is not None:
            self.mac.last_observation = obs

    def _ref_center(self, ref: str) -> tuple[float, float]:
        el = None
        if self.last_observation is not None:
            el = next((e for e in self.last_observation.elements if e.ref == ref), None)
        if el is None or el.bbox is None:
            raise ElementNotFound(
                f"desktop element {ref} not found in the last observation",
                details={"ref": ref, "hint": "observe the desktop (with OCR) to get element refs"},
            )
        return el.bbox.center

    # ------------------------------------------------------------------ input (xdotool, Linux X11 only)
    async def click(
        self,
        *,
        ref: str | None = None,
        x: float | None = None,
        y: float | None = None,
        button: Literal["left", "right", "middle"] = "left",
        double: bool = False,
    ) -> None:
        self._require("click")
        if self.mac is not None:
            await self.mac.click(ref=ref, x=x, y=y, button=button, double=double)
            return
        if ref:
            x, y = self._ref_center(ref)
        if x is None or y is None:
            raise ValidationFailure("click requires ref or x and y")
        btn = {"left": "1", "middle": "2", "right": "3"}[button]
        argv = ["xdotool", "mousemove", str(round(x)), str(round(y)), "click"]
        if double:
            argv += ["--repeat", "2"]
        await _run([*argv, btn])

    async def type_text(self, text: str, *, ref: str | None = None, clear: bool = False, submit: bool = False) -> None:
        self._require("type")
        if self.mac is not None:
            await self.mac.type_text(text, ref=ref, clear=clear, submit=submit)
            return
        if ref:
            await self.click(ref=ref)
        if clear:
            await _run(["xdotool", "key", "--clearmodifiers", "ctrl+a", "BackSpace"])
        await _run(["xdotool", "type", "--delay", "12", "--", text], timeout=max(5.0, len(text) * 0.05))
        if submit:
            await _run(["xdotool", "key", "Return"])

    async def press_keys(self, keys: str) -> None:
        self._require("keys")
        if self.mac is not None:
            await self.mac.press_chord(keys)
            return
        await _run(["xdotool", "key", "--clearmodifiers", "--", to_xdotool_keys(keys)])

    async def scroll(
        self,
        *,
        dx: float = 0,
        dy: float = 600,
        ref: str | None = None,
        x: float | None = None,
        y: float | None = None,
    ) -> None:
        self._require("scroll")
        if self.mac is not None:
            await self.mac.scroll(dx=dx, dy=dy, ref=ref, x=x, y=y)
            return
        if not ref and x is not None and y is not None:
            await _run(["xdotool", "mousemove", str(round(x)), str(round(y))])
        if ref:
            x, y = self._ref_center(ref)
            await _run(["xdotool", "mousemove", str(round(x)), str(round(y))])
        for amount, neg, pos in ((dy, "4", "5"), (dx, "6", "7")):
            clicks = min(50, round(abs(amount) / 120))
            if clicks:
                await _run(["xdotool", "click", "--repeat", str(clicks), neg if amount < 0 else pos])

    async def drag(
        self,
        *,
        from_ref: str | None = None,
        to_ref: str | None = None,
        from_xy: tuple[float, float] | None = None,
        to_xy: tuple[float, float] | None = None,
    ) -> None:
        self._require("drag")
        if self.mac is not None:
            await self.mac.drag(self.mac.drag_point(from_ref, from_xy), self.mac.drag_point(to_ref, to_xy))
            return
        start = self._ref_center(from_ref) if from_ref else from_xy
        end = self._ref_center(to_ref) if to_ref else to_xy
        if start is None or end is None:
            raise ValidationFailure("drag requires source and destination")
        await _run(["xdotool", "mousemove", str(round(start[0])), str(round(start[1])), "mousedown", "1"])
        await _run(["xdotool", "mousemove", str(round(end[0])), str(round(end[1])), "mouseup", "1"])

    async def open_app(self, name: str) -> AppInfo | None:
        """Open/activate an application by name (macOS only). Returns the frontmost app afterwards."""
        self._require("open_app")
        if self.mac is None:
            raise ComputerCapabilityUnsupported("opening applications is only implemented on macOS")
        return await self.mac.open_app(name)


__all__ = ["INPUT_CAPS", "DesktopSession", "detect_capabilities", "to_xdotool_keys"]
