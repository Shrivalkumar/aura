"""macOS desktop backend: Quartz CGEvent input, Accessibility (AX) perception, NSWorkspace.

Split in two so the logic is testable without a Mac:

* ``MacHost`` — a thin protocol over the OS primitives (permission probes, cursor, display
  geometry, window list, screenshots, AX tree, raw CGEvents). ``PyObjCHost`` implements it
  with pyobjc (``pip install -e ".[macos]"``); tests substitute a fake.
* ``MacDesktop`` — everything else: capability honesty (nothing is advertised unless the OS
  permission is really granted and, for input, the operator opted in), Retina coordinate
  conversion, element refs, the failsafe corner, and the input sequences.

Coordinates: everything model-facing (element bboxes, click x/y) is in the pixel space of
the most recent screenshot the model saw. CGEvents use points. ``DisplayGeometry`` converts.
Screenshots are downscaled to point resolution by default, so normally 1 px == 1 pt, but the
conversion is always applied, never assumed.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from PIL import Image

from app.computer.base import BBox, DisplayGeometry, Observation, Screenshot, UIElement
from app.computer.desktop.keys import MAC_KEYCODES, MAC_MODIFIER_FLAGS, MAC_MODIFIER_KEYCODES, parse_chord
from app.core.errors import (
    BackendUnavailable,
    ComputerCapabilityUnsupported,
    ElementNotFound,
    EmergencyStopActive,
    ValidationFailure,
)
from app.perception.accessibility import INTERACTIVE_ROLES
from app.perception.screenshots import decode_png, downscale, encode_png

MouseButton = Literal["left", "right", "middle"]

INPUT_CAPS = frozenset({"click", "type", "keys", "scroll", "drag"})
MAC_INPUT_CAPS = INPUT_CAPS | {"open_app"}
FAILSAFE_RADIUS_PT = 3.0
FAILSAFE_REASON = "macOS failsafe corner"
SETTINGS_AX = "System Settings → Privacy & Security → Accessibility"
SETTINGS_SCREEN = "System Settings → Privacy & Security → Screen Recording"
HOST_CONTROL_HINT = (
    "host input control is off: set AURA_DESKTOP_HOST_CONTROL=true and restart AURA to let it "
    "operate this Mac (every input still goes through policy and approvals)"
)

# Bounds for accessibility perception.
AX_MAX_NODES = 400
AX_MAX_DEPTH = 30
AX_TIME_BUDGET_S = 1.5
AX_MESSAGING_TIMEOUT_S = 0.25
AX_MAX_CHILDREN = 200
MAX_LABEL = 120
MAX_VALUE = 200
MAX_TEXT = 4000
MAX_TYPE_CHARS = 5000
_APP_NAME_RX = re.compile(r"^[\w][\w .+&'()-]{0,63}$")


def pyobjc_available() -> bool:
    return all(importlib.util.find_spec(m) is not None for m in ("Quartz", "ApplicationServices", "AppKit"))


# ============================================================================ data types
@dataclass(frozen=True)
class AppInfo:
    name: str
    bundle_id: str = ""
    pid: int | None = None


@dataclass(frozen=True)
class WindowInfo:
    owner: str
    pid: int | None
    title: str = ""
    layer: int = 0


@dataclass
class AXNode:
    role: str
    subrole: str = ""
    title: str = ""
    description: str = ""
    value: str | None = None
    placeholder: str = ""
    frame: tuple[float, float, float, float] | None = None  # points: x, y, w, h
    enabled: bool = True
    focused: bool = False
    secure: bool = False
    actions: tuple[str, ...] = ()
    depth: int = 0
    pid: int | None = None
    in_dialog: bool = False  # inside a sheet / dialog window (confirmation context)
    handle: Any = field(default=None, repr=False, compare=False)

    @property
    def label(self) -> str:
        return self.title or self.description or self.placeholder or ""


class KillSwitchLike(Protocol):
    @property
    def engaged(self) -> bool: ...

    def engage(self, reason: str = ...) -> None: ...


class MacHost(Protocol):
    """OS primitives. All methods are synchronous and individually bounded."""

    def accessibility_trusted(self) -> bool: ...
    def screen_capture_allowed(self) -> bool: ...
    def cursor_position(self) -> tuple[float, float]: ...
    def display_geometry(self) -> tuple[float, float, float]:
        """(width_pt, height_pt, backing_scale) of the main display."""
        ...

    def frontmost_app(self) -> AppInfo | None: ...
    def front_window_title(self, pid: int | None) -> str:
        """Title of the frontmost app's focused window ("" if unknown)."""
        ...

    def app_for_pid(self, pid: int) -> AppInfo | None: ...
    def windows(self, limit: int) -> list[WindowInfo]: ...
    def capture_main_display(self) -> Image.Image: ...
    def ax_snapshot(self, pid: int, *, max_nodes: int, max_depth: int, time_budget_s: float) -> list[AXNode]: ...
    def ax_element_at(self, x_pt: float, y_pt: float) -> AXNode | None: ...
    def ax_focused_element(self) -> AXNode | None: ...
    def ax_press(self, handle: Any) -> bool: ...
    def mouse_event(
        self, kind: Literal["move", "down", "up", "drag"], x_pt: float, y_pt: float, button: MouseButton, clicks: int
    ) -> None: ...
    def scroll_event(self, dx_px: int, dy_px: int) -> None:
        """Positive dy scrolls the content down (like a browser ``window.scrollBy``)."""
        ...

    def key_event(self, keycode: int, down: bool, flags: int) -> None: ...
    def unicode_event(self, text: str) -> None: ...
    def open_app(self, name: str) -> None: ...


# ============================================================================ responsible process
def responsible_app(max_depth: int = 10) -> str | None:
    """Best guess at the .app bundle macOS attributes our permissions to (the launching terminal/IDE).

    TCC grants Accessibility / Screen Recording to the *responsible* app, which for a CLI
    process is usually the terminal (Terminal, iTerm, VS Code...) rather than python itself.
    Walks the parent chain with ``ps`` (argv, no shell, bounded).
    """
    pid = os.getppid()
    for _ in range(max_depth):
        try:
            res = subprocess.run(
                ["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True, timeout=2, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return None
        line = res.stdout.strip()
        if not line:
            return None
        ppid_s, _, comm = line.partition(" ")
        comm = comm.strip()
        if ".app/" in comm:
            return comm.split(".app/")[0] + ".app"
        try:
            ppid = int(ppid_s)
        except ValueError:
            return None
        if ppid <= 1:
            return None
        pid = ppid
    return None


@dataclass(frozen=True)
class MacPermissions:
    accessibility: bool
    screen_recording: bool
    python: str
    responsible_app: str | None

    @property
    def grantee(self) -> str:
        if self.responsible_app:
            return f"'{Path(self.responsible_app).stem}' ({self.responsible_app}, the app that launched AURA)"
        return f"the Python binary {self.python}"

    def accessibility_hint(self) -> str:
        return (
            f"Accessibility permission not granted to {self.grantee} — {SETTINGS_AX}: add and enable it "
            f"(Python binary: {self.python}), then restart AURA"
        )

    def screen_hint(self) -> str:
        return (
            f"Screen Recording permission not granted to {self.grantee} — {SETTINGS_SCREEN}: add and enable it "
            "(macOS applies it only after AURA restarts)"
        )


_DIALOG_SUBROLES = frozenset({"AXDialog", "AXSystemDialog", "AXFloatingWindow"})


# ============================================================================ pyobjc host
class PyObjCHost:
    """Real macOS primitives via pyobjc. Import is lazy so non-mac hosts never load it."""

    def __init__(self) -> None:
        import AppKit
        import ApplicationServices
        import Quartz

        self.Q: Any = Quartz
        self.AX: Any = ApplicationServices
        self.AppKit: Any = AppKit

    # --- permissions
    def accessibility_trusted(self) -> bool:
        return bool(self.AX.AXIsProcessTrusted())

    def screen_capture_allowed(self) -> bool:
        fn = getattr(self.Q, "CGPreflightScreenCaptureAccess", None)
        return bool(fn()) if fn is not None else True  # < macOS 10.15 has no such permission

    # --- geometry
    def cursor_position(self) -> tuple[float, float]:
        ev = self.Q.CGEventCreate(None)
        p = self.Q.CGEventGetLocation(ev)
        return (float(p.x), float(p.y))

    def display_geometry(self) -> tuple[float, float, float]:
        did = self.Q.CGMainDisplayID()
        b = self.Q.CGDisplayBounds(did)
        w, h = float(b.size.width), float(b.size.height)
        scale = 1.0
        mode = self.Q.CGDisplayCopyDisplayMode(did)
        if mode is not None and w:
            scale = float(self.Q.CGDisplayModeGetPixelWidth(mode)) / w
        return (w, h, scale)

    # --- apps / windows
    def app_for_pid(self, pid: int) -> AppInfo | None:
        app = self.AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return None
        return AppInfo(name=str(app.localizedName() or ""), bundle_id=str(app.bundleIdentifier() or ""), pid=pid)

    def _raw_windows(self) -> list[dict[str, Any]]:
        opts = self.Q.kCGWindowListOptionOnScreenOnly | self.Q.kCGWindowListExcludeDesktopElements
        return list(self.Q.CGWindowListCopyWindowInfo(opts, self.Q.kCGNullWindowID) or [])

    def frontmost_app(self) -> AppInfo | None:
        # 1) AX focused application (live, needs Accessibility).
        if self.accessibility_trusted():
            sw = self.AX.AXUIElementCreateSystemWide()
            self.AX.AXUIElementSetMessagingTimeout(sw, AX_MESSAGING_TIMEOUT_S)
            err, app_el = self.AX.AXUIElementCopyAttributeValue(sw, "AXFocusedApplication", None)
            if err == 0 and app_el is not None:
                perr, pid = self.AX.AXUIElementGetPid(app_el, None)
                if perr == 0 and (info := self.app_for_pid(int(pid))):
                    return info
        # 2) Front-most normal (layer 0) on-screen window owner — no permission needed.
        for w in self._raw_windows():
            if int(w.get("kCGWindowLayer", 1)) == 0 and w.get("kCGWindowOwnerPID"):
                pid = int(w["kCGWindowOwnerPID"])
                return self.app_for_pid(pid) or AppInfo(name=str(w.get("kCGWindowOwnerName", "")), pid=pid)
        # 3) NSWorkspace (can be stale without a main run loop, hence last).
        app = self.AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return None
        return AppInfo(
            name=str(app.localizedName() or ""),
            bundle_id=str(app.bundleIdentifier() or ""),
            pid=int(app.processIdentifier()),
        )

    def front_window_title(self, pid: int | None) -> str:
        if pid is not None and self.accessibility_trusted():
            app = self.AX.AXUIElementCreateApplication(pid)
            self.AX.AXUIElementSetMessagingTimeout(app, AX_MESSAGING_TIMEOUT_S)
            win = self._attr(app, "AXFocusedWindow")
            if win is not None:
                return str(self._attr(win, "AXTitle") or "")[:MAX_LABEL]
        for w in self._raw_windows():
            if int(w.get("kCGWindowLayer", 1)) == 0 and (pid is None or w.get("kCGWindowOwnerPID") == pid):
                return str(w.get("kCGWindowName", "") or "")[:MAX_LABEL]  # needs Screen Recording
        return ""

    def windows(self, limit: int) -> list[WindowInfo]:
        out: list[WindowInfo] = []
        for w in self._raw_windows():
            layer = int(w.get("kCGWindowLayer", 0))
            if layer != 0:
                continue
            out.append(
                WindowInfo(
                    owner=str(w.get("kCGWindowOwnerName", "")),
                    pid=int(w["kCGWindowOwnerPID"]) if w.get("kCGWindowOwnerPID") else None,
                    title=str(w.get("kCGWindowName", "") or ""),  # empty without Screen Recording
                    layer=layer,
                )
            )
            if len(out) >= limit:
                break
        return out

    # --- screenshots
    def capture_main_display(self) -> Image.Image:
        if importlib.util.find_spec("mss") is not None:
            import mss

            factory = getattr(mss, "MSS", None) or mss.mss
            with factory() as sct:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                raw = sct.grab(mon)
                return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        exe = shutil.which("screencapture")
        if exe is None:
            raise BackendUnavailable("neither mss nor screencapture is available for screenshots")
        with tempfile.TemporaryDirectory(prefix="aura-shot-") as d:
            path = Path(d) / "shot.png"
            argv = [exe, "-x", "-m", "-t", "png", str(path)]
            res = subprocess.run(argv, capture_output=True, timeout=10, check=False)
            if res.returncode != 0 or not path.exists():
                raise BackendUnavailable(f"screencapture failed (exit {res.returncode})")
            with Image.open(path) as img:
                return img.convert("RGB")

    # --- accessibility
    def _attr(self, el: Any, name: str) -> Any:
        err, val = self.AX.AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None

    def _ax_value(self, val: Any, kind: Any) -> Any:
        if val is None:
            return None
        res = self.AX.AXValueGetValue(val, kind, None)
        if isinstance(res, tuple):
            ok, out = res[0], res[-1]
            return out if ok else None
        return res

    def _node(self, el: Any, depth: int, pid: int | None, in_dialog: bool = False) -> AXNode:
        role = str(self._attr(el, "AXRole") or "")
        subrole = str(self._attr(el, "AXSubrole") or "")
        secure = role == "AXSecureTextField" or subrole == "AXSecureTextField"
        value: str | None = None
        if not secure:
            raw = self._attr(el, "AXValue")
            if isinstance(raw, str | int | float) and not isinstance(raw, bool):
                value = str(raw)[:MAX_VALUE]
        frame = None
        pos = self._ax_value(self._attr(el, "AXPosition"), self.AX.kAXValueCGPointType)
        size = self._ax_value(self._attr(el, "AXSize"), self.AX.kAXValueCGSizeType)
        if pos is not None and size is not None:
            frame = (float(pos.x), float(pos.y), float(size.width), float(size.height))
        err, actions = self.AX.AXUIElementCopyActionNames(el, None)
        enabled = self._attr(el, "AXEnabled")
        if pid is None:
            perr, p = self.AX.AXUIElementGetPid(el, None)
            pid = int(p) if perr == 0 else None
        return AXNode(
            role=role,
            subrole=subrole,
            title=str(self._attr(el, "AXTitle") or "")[:MAX_LABEL],
            description=str(self._attr(el, "AXDescription") or "")[:MAX_LABEL],
            value=value,
            placeholder=str(self._attr(el, "AXPlaceholderValue") or "")[:MAX_LABEL],
            frame=frame,
            enabled=True if enabled is None else bool(enabled),
            focused=bool(self._attr(el, "AXFocused")),
            secure=secure,
            actions=tuple(str(a) for a in (actions or ()))[:10] if err == 0 else (),
            depth=depth,
            pid=pid,
            in_dialog=in_dialog or role == "AXSheet" or subrole in _DIALOG_SUBROLES,
            handle=el,
        )

    def ax_snapshot(self, pid: int, *, max_nodes: int, max_depth: int, time_budget_s: float) -> list[AXNode]:
        app = self.AX.AXUIElementCreateApplication(pid)
        self.AX.AXUIElementSetMessagingTimeout(app, AX_MESSAGING_TIMEOUT_S)
        roots: list[tuple[Any, int, bool]] = []
        win = self._attr(app, "AXFocusedWindow") or self._attr(app, "AXMainWindow")
        if win is None:
            wins = self._attr(app, "AXWindows") or []
            win = wins[0] if len(wins) else None
        if win is not None:
            roots.append((win, 0, False))
        menubar = self._attr(app, "AXMenuBar")
        deadline = time.monotonic() + time_budget_s
        out: list[AXNode] = []
        queue: deque[tuple[Any, int, bool]] = deque(roots)
        visited = 0
        while queue and len(out) < max_nodes and visited < max_nodes * 4 and time.monotonic() < deadline:
            el, depth, in_dialog = queue.popleft()
            visited += 1
            node = self._node(el, depth, pid, in_dialog)
            out.append(node)
            if depth < max_depth:
                children = self._attr(el, "AXChildren") or []
                queue.extend((c, depth + 1, node.in_dialog) for c in list(children)[:AX_MAX_CHILDREN])
        # Top-level menu bar items (File, Edit, ...) — one level only, bounded.
        if menubar is not None and time.monotonic() < deadline:
            for item in list(self._attr(menubar, "AXChildren") or [])[:20]:
                out.append(self._node(item, 1, pid))
        return out

    def ax_element_at(self, x_pt: float, y_pt: float) -> AXNode | None:
        sw = self.AX.AXUIElementCreateSystemWide()
        self.AX.AXUIElementSetMessagingTimeout(sw, AX_MESSAGING_TIMEOUT_S)
        err, el = self.AX.AXUIElementCopyElementAtPosition(sw, float(x_pt), float(y_pt), None)
        if err != 0 or el is None:
            return None
        return self._node(el, 0, None)

    def ax_focused_element(self) -> AXNode | None:
        sw = self.AX.AXUIElementCreateSystemWide()
        self.AX.AXUIElementSetMessagingTimeout(sw, AX_MESSAGING_TIMEOUT_S)
        el = self._attr(sw, "AXFocusedUIElement")
        return self._node(el, 0, None) if el is not None else None

    def ax_press(self, handle: Any) -> bool:
        return bool(self.AX.AXUIElementPerformAction(handle, "AXPress") == 0)

    # --- events
    def _post(self, ev: Any) -> None:
        self.Q.CGEventPost(self.Q.kCGHIDEventTap, ev)

    def mouse_event(
        self, kind: Literal["move", "down", "up", "drag"], x_pt: float, y_pt: float, button: MouseButton, clicks: int
    ) -> None:
        Q = self.Q
        table = {
            "left": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGEventLeftMouseDragged, Q.kCGMouseButtonLeft),
            "right": (
                Q.kCGEventRightMouseDown,
                Q.kCGEventRightMouseUp,
                Q.kCGEventRightMouseDragged,
                Q.kCGMouseButtonRight,
            ),
            "middle": (
                Q.kCGEventOtherMouseDown,
                Q.kCGEventOtherMouseUp,
                Q.kCGEventOtherMouseDragged,
                Q.kCGMouseButtonCenter,
            ),
        }
        down, up, dragged, btn = table[button]
        etype = {"move": Q.kCGEventMouseMoved, "down": down, "up": up, "drag": dragged}[kind]
        ev = Q.CGEventCreateMouseEvent(None, etype, Q.CGPointMake(x_pt, y_pt), btn)
        if kind in ("down", "up"):
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, clicks)
        Q.CGEventSetFlags(ev, 0)  # a modifier the user is holding must not turn this into cmd-click
        self._post(ev)

    def scroll_event(self, dx_px: int, dy_px: int) -> None:
        ev = self.Q.CGEventCreateScrollWheelEvent(None, self.Q.kCGScrollEventUnitPixel, 2, -int(dy_px), -int(dx_px))
        self._post(ev)

    def key_event(self, keycode: int, down: bool, flags: int) -> None:
        ev = self.Q.CGEventCreateKeyboardEvent(None, keycode, down)
        self.Q.CGEventSetFlags(ev, flags)
        self._post(ev)

    def unicode_event(self, text: str) -> None:
        units = len(text.encode("utf-16-le")) // 2
        for down in (True, False):
            ev = self.Q.CGEventCreateKeyboardEvent(None, 0, down)
            self.Q.CGEventSetFlags(ev, 0)
            self.Q.CGEventKeyboardSetUnicodeString(ev, units, text)
            self._post(ev)

    def open_app(self, name: str) -> None:
        res = subprocess.run(["open", "-a", name], capture_output=True, text=True, timeout=15, check=False)
        if res.returncode != 0:
            raise BackendUnavailable(f"could not open app {name!r}", details={"stderr": res.stderr[:300]})


# ============================================================================ role mapping
_AX_ROLES = {
    "AXButton": "button",
    "AXMenuButton": "button",
    "AXDisclosureTriangle": "button",
    "AXColorWell": "button",
    "AXDockItem": "button",
    "AXPopUpButton": "combobox",
    "AXComboBox": "combobox",
    "AXTextField": "textbox",
    "AXSecureTextField": "textbox",
    "AXTextArea": "textbox",
    "AXCheckBox": "checkbox",
    "AXRadioButton": "radio",
    "AXLink": "link",
    "AXMenuItem": "menuitem",
    "AXMenuBarItem": "menuitem",
    "AXSlider": "slider",
    "AXIncrementor": "spinbutton",
    "AXStaticText": "text",
    "AXHeading": "heading",
    "AXImage": "image",
    "AXWindow": "window",
    "AXToolbar": "toolbar",
    "AXGroup": "group",
    "AXScrollArea": "scrollarea",
    "AXWebArea": "document",
    "AXList": "list",
    "AXOutline": "tree",
    "AXTable": "table",
    "AXRow": "row",
    "AXCell": "cell",
    "AXTabGroup": "tablist",
}
_AX_SUBROLES = {"AXSearchField": "searchbox", "AXSwitch": "switch", "AXTabButton": "tab", "AXToggle": "button"}


def ax_role(node: AXNode) -> str:
    return _AX_SUBROLES.get(node.subrole) or _AX_ROLES.get(node.role) or (node.role.removeprefix("AX").lower() or "?")


def ax_interactive(node: AXNode) -> bool:
    return ax_role(node) in INTERACTIVE_ROLES or "AXPress" in node.actions


def node_to_element(node: AXNode, ref: str, geometry: DisplayGeometry | None, app: AppInfo | None = None) -> UIElement:
    role = ax_role(node)
    name = node.label
    if not name and role in {"text", "heading"} and node.value:
        name = node.value
    bbox = None
    if node.frame is not None:
        x, y, w, h = node.frame
        if geometry is not None:
            (ix, iy), (iw, ih) = geometry.to_image(x, y), geometry.to_image(w, h)
        else:
            ix, iy, iw, ih = x, y, w, h
        bbox = BBox(x=round(ix, 1), y=round(iy, 1), width=round(iw, 1), height=round(ih, 1))
    attrs: dict[str, str] = {"ax_role": node.role}
    if node.subrole:
        attrs["ax_subrole"] = node.subrole
    if node.secure:
        attrs["secure"] = "true"
    if not node.enabled:
        attrs["disabled"] = "true"
    if node.focused:
        attrs["focused"] = "true"
    if node.in_dialog:
        attrs["in_dialog"] = "true"
    if node.placeholder and node.placeholder != name:
        attrs["placeholder"] = node.placeholder[:MAX_LABEL]
    if node.description and node.description != name:
        attrs["description"] = node.description[:MAX_LABEL]
    if app is not None:
        attrs["app"] = app.name
        if app.bundle_id:
            attrs["bundle_id"] = app.bundle_id
    return UIElement(
        ref=ref,
        role=role,
        name=name[:MAX_LABEL],
        value=None if node.secure else (node.value[:MAX_VALUE] if node.value and role not in {"text"} else None),
        bbox=bbox,
        source="accessibility",
        interactive=ax_interactive(node),
        attributes=attrs,
    )


def _worth_listing(node: AXNode) -> bool:
    role = ax_role(node)
    if ax_interactive(node):
        return True
    if role in {"text", "heading"}:
        return bool(node.value or node.title)
    return role == "image" and bool(node.description)


@dataclass
class _Target:
    """Internal record of an AX element the model can reference by ref."""

    frame: tuple[float, float, float, float] | None
    handle: Any
    actions: tuple[str, ...]


# ============================================================================ backend logic
class MacDesktop:
    def __init__(
        self,
        host: MacHost,
        *,
        host_control: bool = False,
        sandboxed: bool = False,
        killswitch: KillSwitchLike | None = None,
        max_screenshot_side: int | None = None,
        responsible: str | None = None,
        action_delay_s: float = 0.03,
    ) -> None:
        self.host = host
        self.host_control = host_control
        self.sandboxed = sandboxed
        self.killswitch = killswitch
        self.max_screenshot_side = max_screenshot_side
        self.responsible = responsible
        self.action_delay_s = action_delay_s
        self.image_size: tuple[int, int] | None = None
        self._targets: dict[str, _Target] = {}
        self.last_observation: Observation | None = None
        self.last_screenshot: Screenshot | None = None
        self.permissions = self.probe_permissions()

    # ------------------------------------------------------------------ permissions / capabilities
    def probe_permissions(self) -> MacPermissions:
        self.permissions = MacPermissions(
            accessibility=self.host.accessibility_trusted(),
            screen_recording=self.host.screen_capture_allowed(),
            python=os.path.realpath(sys.executable),
            responsible_app=self.responsible,
        )
        return self.permissions

    @property
    def input_opted_in(self) -> bool:
        return self.host_control or self.sandboxed

    def capabilities(self) -> tuple[frozenset[str], list[str]]:
        p = self.permissions
        caps: set[str] = {"active_window", "windows"}
        notes: list[str] = []
        if p.screen_recording:
            caps.add("screenshot")
        else:
            notes.append(p.screen_hint())
        if p.accessibility:
            caps.add("accessibility")
            if self.input_opted_in:
                caps |= MAC_INPUT_CAPS
            else:
                notes.append(HOST_CONTROL_HINT)
        else:
            notes.append(p.accessibility_hint())
            if not self.input_opted_in:
                notes.append(HOST_CONTROL_HINT)
        return frozenset(caps), notes

    def status(self) -> dict[str, Any]:
        p = self.permissions
        return {
            "platform": "macos",
            "accessibility": p.accessibility,
            "screen_recording": p.screen_recording,
            "host_control": self.host_control,
            "sandboxed": self.sandboxed,
            "responsible_app": p.responsible_app,
            "python": p.python,
        }

    def unsupported(self, cap: str) -> ComputerCapabilityUnsupported:
        p = self.permissions
        if cap == "screenshot":
            why = p.screen_hint()
        elif cap == "accessibility" or not p.accessibility:
            why = p.accessibility_hint()
        elif not self.input_opted_in:
            why = HOST_CONTROL_HINT
        else:
            why = f"desktop '{cap}' is not available"
        return ComputerCapabilityUnsupported(f"macOS desktop '{cap}' unavailable: {why}", details={"capability": cap})

    # ------------------------------------------------------------------ geometry
    def geometry(self) -> DisplayGeometry:
        w, h, scale = self.host.display_geometry()
        iw, ih = self.image_size if self.image_size else (None, None)
        return DisplayGeometry(width_pt=w, height_pt=h, backing_scale=scale, image_width=iw, image_height=ih)

    def to_points(self, x: float, y: float) -> tuple[float, float]:
        geo = self.geometry()
        px, py = geo.to_points(x, y)
        if not (0 <= px <= geo.width_pt and 0 <= py <= geo.height_pt):
            raise ValidationFailure(
                f"point ({x:g}, {y:g}) is outside the screen ({geo.describe()})", details={"x": x, "y": y}
            )
        return px, py

    # ------------------------------------------------------------------ safety
    def check_failsafe(self) -> None:
        """Abort and engage the kill switch if the user parked the cursor in the top-left corner."""
        if self.killswitch is not None and self.killswitch.engaged:
            raise EmergencyStopActive("emergency stop is active; desktop input refused")
        x, y = self.host.cursor_position()
        if abs(x) <= FAILSAFE_RADIUS_PT and abs(y) <= FAILSAFE_RADIUS_PT:
            if self.killswitch is not None:
                self.killswitch.engage(FAILSAFE_REASON)
            raise EmergencyStopActive(
                f"{FAILSAFE_REASON}: the mouse pointer is in the top-left screen corner, so desktop input was "
                "aborted and the emergency stop engaged. Release it in the AURA dashboard to continue.",
                details={"cursor": [x, y]},
            )

    @staticmethod
    def _reject_corner(x_pt: float, y_pt: float) -> None:
        if x_pt <= FAILSAFE_RADIUS_PT * 2 and y_pt <= FAILSAFE_RADIUS_PT * 2:
            raise ValidationFailure("the top-left screen corner is reserved for the failsafe; refusing to move there")

    # ------------------------------------------------------------------ perception
    def capture(self) -> Screenshot:
        try:
            img = self.host.capture_main_display()
        except BackendUnavailable:
            raise
        except Exception as exc:
            raise BackendUnavailable(f"desktop screenshot failed: {exc}") from exc
        w_pt, h_pt, _ = self.host.display_geometry()
        if w_pt and h_pt and img.width > w_pt:  # Retina: bring pixels down to points
            img = img.resize((round(w_pt), round(h_pt)), Image.Resampling.LANCZOS)
        if self.max_screenshot_side:
            img = downscale(img, self.max_screenshot_side)
        self.image_size = (img.width, img.height)
        shot = Screenshot(png_b64=encode_png(img), width=img.width, height=img.height, source="desktop")
        self.last_screenshot = shot
        return shot

    def frontmost(self) -> AppInfo | None:
        try:
            return self.host.frontmost_app()
        except Exception:
            return None

    def front_window_title(self, app: AppInfo | None) -> str:
        try:
            return self.host.front_window_title(app.pid if app else None)
        except Exception:
            return ""

    def state_digest(self) -> str:
        """Hash of app, windows and AX elements, without touching the model's refs (for verification)."""
        h = hashlib.sha256()
        app = self.frontmost()
        h.update(((app.bundle_id or app.name) if app else "").encode())
        with_titles = [f"{w.owner}:{w.title}" for w in self.host.windows(30)]
        h.update("|".join(with_titles).encode())
        if self.permissions.accessibility and app is not None and app.pid is not None:
            for n in self.host.ax_snapshot(app.pid, max_nodes=AX_MAX_NODES, max_depth=AX_MAX_DEPTH, time_budget_s=1.0):
                h.update(f"{n.role}\x1f{n.label}\x1f{n.value or ''}\x1f{n.focused}\x1f{n.frame}\x1e".encode())
        return h.hexdigest()

    def elements(self, app: AppInfo | None, max_elements: int, geo: DisplayGeometry) -> tuple[list[UIElement], str]:
        if app is None or app.pid is None:
            return [], ""
        nodes = self.host.ax_snapshot(
            app.pid, max_nodes=AX_MAX_NODES, max_depth=AX_MAX_DEPTH, time_budget_s=AX_TIME_BUDGET_S
        )
        self._targets = {}
        els: list[UIElement] = []
        texts: list[str] = []
        for node in nodes:
            if ax_role(node) == "text" and (node.value or node.title):
                texts.append((node.value or node.title or "")[:MAX_VALUE])
            if not _worth_listing(node) or len(els) >= max_elements:
                continue
            ref = f"e{len(els) + 1}"
            els.append(node_to_element(node, ref, geo, app))
            self._targets[ref] = _Target(frame=node.frame, handle=node.handle, actions=node.actions)
        return els, "\n".join(texts)[:MAX_TEXT]

    def hit_test(self, x: float, y: float) -> UIElement | None:
        """Live AX element at a screenshot-space point (sync, bounded by the AX messaging timeout)."""
        if not self.permissions.accessibility:
            return None
        try:
            px, py = self.geometry().to_points(x, y)
            node = self.host.ax_element_at(px, py)
        except Exception:
            return None
        if node is None:
            return None
        app = self.host.app_for_pid(node.pid) if node.pid else None
        return node_to_element(node, "hit", self.geometry(), app)

    def focused_element(self) -> UIElement | None:
        if not self.permissions.accessibility:
            return None
        try:
            node = self.host.ax_focused_element()
        except Exception:
            return None
        if node is None:
            return None
        app = self.host.app_for_pid(node.pid) if node.pid else None
        return node_to_element(node, "focused", self.geometry(), app)

    async def observe(self, *, screenshot: bool, max_elements: int, caps: frozenset[str]) -> Observation:
        warnings: list[str] = []
        layers: list[str] = []
        shot: Screenshot | None = None
        if screenshot and "screenshot" in caps:
            shot = await asyncio.to_thread(self.capture)
            layers.append("screenshot")
        elif "screenshot" not in caps:
            warnings.append(f"no desktop screenshot: {self.permissions.screen_hint()}")
        app = await asyncio.to_thread(self.frontmost)
        wins = await asyncio.to_thread(self.host.windows, 30)
        geo = self.geometry()
        elements: list[UIElement] = []
        text = ""
        if "accessibility" in caps:
            try:
                elements, text = await asyncio.to_thread(self.elements, app, max_elements, geo)
                layers.append("accessibility")
            except Exception as exc:
                warnings.append(f"accessibility tree unavailable: {type(exc).__name__}")
        else:
            warnings.append(f"no accessibility elements: {self.permissions.accessibility_hint()}")
        if not ({"click"} & caps):
            warnings.append(
                "desktop input is not available"
                + ("" if self.permissions.accessibility and self.input_opted_in else f" ({HOST_CONTROL_HINT})")
            )
        win_names = [f"{w.owner}: {w.title}"[:120] if w.title else w.owner[:120] for w in wins]
        h = hashlib.sha256()
        h.update(((app.bundle_id or app.name) if app else "").encode())
        h.update("|".join(win_names).encode())
        for e in elements:
            h.update(f"{e.role}\x1f{e.name}\x1f{e.value or ''}\x1f{e.attributes.get('focused', '')}\x1e".encode())
        if shot is not None:
            small = downscale(decode_png(shot.png_b64).convert("L"), 128)
            h.update(bytes(b // 16 for b in small.tobytes()))
        obs = Observation(
            source="desktop",
            title=win_names[0] if win_names else None,
            active_app=(f"{app.name} ({app.bundle_id})" if app and app.bundle_id else (app.name if app else None)),
            windows=win_names,
            elements=elements,
            text=text,
            screenshot=shot,
            fingerprint=h.hexdigest(),
            perception_layers=layers,
            display=geo,
            warnings=warnings,
        )
        self.last_observation = obs
        return obs

    # ------------------------------------------------------------------ targets
    def _ref_point(self, ref: str) -> tuple[float, float] | None:
        """Center of a ref in points, or None if it has no frame (AXPress may still work)."""
        t = self._targets.get(ref)
        if t is not None:
            if t.frame is None:
                return None
            x, y, w, h = t.frame
            return (x + w / 2, y + h / 2)
        el = None
        if self.last_observation is not None:
            el = next((e for e in self.last_observation.elements if e.ref == ref), None)
        if el is None or el.bbox is None:
            raise ElementNotFound(
                f"desktop element {ref} not found in the last observation",
                details={"ref": ref, "hint": "observe the desktop again to get fresh element refs"},
            )
        return self.to_points(*el.bbox.center)

    def _resolve(self, ref: str | None, x: float | None, y: float | None) -> tuple[float, float]:
        if ref:
            pt = self._ref_point(ref)
            if pt is None:
                raise ElementNotFound(f"desktop element {ref} has no on-screen frame", details={"ref": ref})
            return pt
        if x is None or y is None:
            raise ValidationFailure("a ref or both x and y are required")
        return self.to_points(x, y)

    # ------------------------------------------------------------------ input
    async def _pause(self, factor: float = 1.0) -> None:
        await asyncio.sleep(self.action_delay_s * factor)

    async def click(
        self, *, ref: str | None, x: float | None, y: float | None, button: MouseButton, double: bool
    ) -> None:
        self.check_failsafe()
        if ref and button == "left" and not double:
            t = self._targets.get(ref)
            if t is not None and t.frame is None:
                if "AXPress" in t.actions and await asyncio.to_thread(self.host.ax_press, t.handle):
                    return
                raise ElementNotFound(f"desktop element {ref} has no on-screen frame and cannot be pressed")
        px, py = self._resolve(ref, x, y)
        self._reject_corner(px, py)
        self.host.mouse_event("move", px, py, button, 1)
        await self._pause(2)
        self.check_failsafe()
        self.host.mouse_event("down", px, py, button, 1)
        self.host.mouse_event("up", px, py, button, 1)
        if double:
            await self._pause()
            self.host.mouse_event("down", px, py, button, 2)
            self.host.mouse_event("up", px, py, button, 2)

    async def press_chord(self, keys: str) -> None:
        chord = parse_chord(keys)
        code = MAC_KEYCODES.get(chord.key)
        if code is None:
            raise ComputerCapabilityUnsupported(f"key {chord.key!r} cannot be sent on macOS")
        self.check_failsafe()
        order = [m for m in ("cmd", "ctrl", "option", "shift") if m in chord.modifiers]
        flags = 0
        for m in order:
            flags |= MAC_MODIFIER_FLAGS[m]
            self.host.key_event(MAC_MODIFIER_KEYCODES[m], True, flags)
        self.host.key_event(code, True, flags)
        self.host.key_event(code, False, flags)
        for m in reversed(order):
            flags &= ~MAC_MODIFIER_FLAGS[m]
            self.host.key_event(MAC_MODIFIER_KEYCODES[m], False, flags)
        await self._pause()

    async def type_text(self, text: str, *, ref: str | None, clear: bool, submit: bool) -> None:
        if len(text) > MAX_TYPE_CHARS:
            raise ValidationFailure(f"text too long ({len(text)} > {MAX_TYPE_CHARS} chars)")
        self.check_failsafe()
        if ref:
            await self.click(ref=ref, x=None, y=None, button="left", double=False)
            await self._pause(3)
        if clear:
            await self.press_chord("cmd+a")
            await self.press_chord("backspace")
        chunk = ""
        for ch in text:
            if ch in "\r\n\t":
                if chunk:
                    self.check_failsafe()
                    self.host.unicode_event(chunk)
                    chunk = ""
                if ch == "\r":
                    continue
                await self.press_chord("return" if ch == "\n" else "tab")
                continue
            chunk += ch
            if len(chunk) >= 16:
                self.check_failsafe()  # the user can stop long typing mid-way via the corner
                self.host.unicode_event(chunk)
                chunk = ""
                await self._pause(0.5)
        if chunk:
            self.check_failsafe()
            self.host.unicode_event(chunk)
        if submit:
            await self._pause()
            await self.press_chord("return")

    async def scroll(self, *, dx: float, dy: float, ref: str | None, x: float | None, y: float | None) -> None:
        self.check_failsafe()
        if ref or (x is not None and y is not None):
            px, py = self._resolve(ref, x, y)
            self._reject_corner(px, py)
            self.host.mouse_event("move", px, py, "left", 1)
            await self._pause()
        sx, sy = self.geometry().image_to_points
        rx, ry = dx * sx, dy * sy  # scroll distances are given in screenshot pixels too
        steps = max(1, min(50, round(max(abs(rx), abs(ry)) / 100)))
        for _ in range(steps):
            self.check_failsafe()
            self.host.scroll_event(round(rx / steps), round(ry / steps))
            await self._pause(0.5)

    async def drag(self, start: tuple[float, float], end: tuple[float, float]) -> None:
        self.check_failsafe()
        for p in (start, end):
            self._reject_corner(*p)
        self.host.mouse_event("move", start[0], start[1], "left", 1)
        await self._pause(2)
        self.host.mouse_event("down", start[0], start[1], "left", 1)
        steps = 12
        for i in range(1, steps + 1):
            await self._pause(0.5)
            self.check_failsafe()
            x = start[0] + (end[0] - start[0]) * i / steps
            y = start[1] + (end[1] - start[1]) * i / steps
            self.host.mouse_event("drag", x, y, "left", 1)
        self.host.mouse_event("up", end[0], end[1], "left", 1)

    def drag_point(self, ref: str | None, xy: tuple[float, float] | None) -> tuple[float, float]:
        if ref:
            return self._resolve(ref, None, None)
        if xy is None:
            raise ValidationFailure("drag requires source and destination")
        return self.to_points(*xy)

    async def open_app(self, name: str) -> AppInfo | None:
        if not _APP_NAME_RX.match(name):
            raise ValidationFailure(f"invalid application name: {name!r}")
        self.check_failsafe()
        await asyncio.to_thread(self.host.open_app, name)
        app: AppInfo | None = None
        for _ in range(15):
            await asyncio.sleep(0.2)
            app = await asyncio.to_thread(self.frontmost)
            if app is not None and app.name.lower() == name.lower():
                break
        return app


__all__ = [
    "FAILSAFE_REASON",
    "HOST_CONTROL_HINT",
    "INPUT_CAPS",
    "MAC_INPUT_CAPS",
    "AXNode",
    "AppInfo",
    "MacDesktop",
    "MacHost",
    "MacPermissions",
    "PyObjCHost",
    "WindowInfo",
    "ax_role",
    "node_to_element",
    "pyobjc_available",
    "responsible_app",
]
