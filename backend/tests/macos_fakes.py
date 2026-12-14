"""Deterministic stand-in for the macOS primitives (``MacHost``) used by desktop tests.

Records every input event instead of posting it, so tests never touch the real desktop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from app.computer.desktop.macos import AppInfo, AXNode, WindowInfo
from app.computer.desktop.session import DesktopSession
from app.config.settings import Settings
from app.security.killswitch import KillSwitch
from app.tools.base import ToolContext

TEXTEDIT = AppInfo("TextEdit", "com.apple.TextEdit", 101)
TERMINAL = AppInfo("Terminal", "com.apple.Terminal", 202)
FINDER = AppInfo("Finder", "com.apple.finder", 303)
CHROME = AppInfo("Google Chrome", "com.google.Chrome", 404)


def node(role: str, title: str = "", frame: tuple[float, float, float, float] | None = None, **kw: Any) -> AXNode:
    kw.setdefault("actions", ("AXPress",) if role in {"AXButton", "AXMenuItem", "AXCheckBox"} else ())
    return AXNode(role=role, title=title, frame=frame, pid=kw.pop("pid", TEXTEDIT.pid), **kw)


@dataclass
class FakeHost:
    ax: bool = True
    screen: bool = True
    cursor: tuple[float, float] = (700.0, 500.0)
    geometry: tuple[float, float, float] = (1470.0, 956.0, 2.0)  # MacBook Air Retina: 2940x1912 px
    app: AppInfo | None = TEXTEDIT
    title: str = "Untitled"
    nodes: list[AXNode] = field(default_factory=list)
    hit: AXNode | None = None
    focused: AXNode | None = None
    apps: dict[int, AppInfo] = field(default_factory=dict)
    events: list[tuple[Any, ...]] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)

    def accessibility_trusted(self) -> bool:
        return self.ax

    def screen_capture_allowed(self) -> bool:
        return self.screen

    def cursor_position(self) -> tuple[float, float]:
        return self.cursor

    def display_geometry(self) -> tuple[float, float, float]:
        return self.geometry

    def frontmost_app(self) -> AppInfo | None:
        return self.app

    def front_window_title(self, pid: int | None) -> str:
        return self.title

    def app_for_pid(self, pid: int) -> AppInfo | None:
        known = {a.pid: a for a in (TEXTEDIT, TERMINAL, FINDER, CHROME)} | self.apps
        return known.get(pid)

    def windows(self, limit: int) -> list[WindowInfo]:
        if self.app is None:
            return []
        return [WindowInfo(owner=self.app.name, pid=self.app.pid, title=self.title)][:limit]

    def capture_main_display(self) -> Image.Image:
        w, h, s = self.geometry
        return Image.new("RGB", (round(w * s), round(h * s)), (200, 200, 200))

    def ax_snapshot(self, pid: int, *, max_nodes: int, max_depth: int, time_budget_s: float) -> list[AXNode]:
        return list(self.nodes)[:max_nodes]

    def ax_element_at(self, x_pt: float, y_pt: float) -> AXNode | None:
        return self.hit

    def ax_focused_element(self) -> AXNode | None:
        return self.focused

    def ax_press(self, handle: Any) -> bool:
        self.events.append(("press", handle))
        return True

    def mouse_event(self, kind: str, x_pt: float, y_pt: float, button: str, clicks: int) -> None:
        self.events.append(("mouse", kind, round(x_pt, 2), round(y_pt, 2), button, clicks))

    def scroll_event(self, dx_px: int, dy_px: int) -> None:
        self.events.append(("scroll", dx_px, dy_px))

    def key_event(self, keycode: int, down: bool, flags: int) -> None:
        self.events.append(("key", keycode, down, flags))

    def unicode_event(self, text: str) -> None:
        self.events.append(("text", text))

    def open_app(self, name: str) -> None:
        self.opened.append(name)


def make_settings(tmp_path: Any, **kw: Any) -> Settings:
    return Settings(
        env="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        data_dir=tmp_path / "data",
        workspace_dirs=[tmp_path],
        _env_file=None,  # type: ignore[call-arg]
        **kw,
    )


def make_session(
    host: FakeHost, settings: Settings, *, killswitch: KillSwitch | None = None, max_side: int | None = None
) -> DesktopSession:
    s = DesktopSession(
        settings=settings, killswitch=killswitch, mac_host=host, platform="darwin", max_screenshot_side=max_side
    )
    assert s.mac is not None
    s.mac.action_delay_s = 0  # no real waiting in tests
    return s


class FakeComputer:
    def __init__(self, session: DesktopSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    def desktop(self) -> DesktopSession:
        return self.session


def make_ctx(session: DesktopSession, settings: Settings, path_guard: Any = None) -> ToolContext:
    return ToolContext(task_id="t1", path_guard=path_guard, computer=FakeComputer(session, settings), settings=settings)
