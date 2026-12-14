"""Computer-interaction contract.

A ``ComputerSession`` is the agent's handle on an environment (a browser, a
desktop). Adapters implement only what they support and declare it in
``capabilities``; callers check before use. Element targeting prefers semantic
selectors (accessibility role/name, DOM) and falls back to coordinates.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from app.computer.browser.session import BrowserSession
    from app.computer.desktop.session import DesktopSession


class BBox(BaseModel):
    x: float
    y: float
    width: float
    height: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.width / 2, self.y + self.height / 2)


class UIElement(BaseModel):
    """A perceivable, possibly interactive element.

    ``ref`` is a session-scoped handle (e.g. "e12") that action tools accept,
    so the model never has to invent coordinates or CSS selectors.
    """

    ref: str
    role: str  # button, link, textbox, checkbox, heading, text, ...
    name: str = ""  # accessible name / visible label
    value: str | None = None
    bbox: BBox | None = None
    source: Literal["accessibility", "dom", "ocr", "vision"] = "dom"
    interactive: bool = False
    attributes: dict[str, str] = Field(default_factory=dict)


class Screenshot(BaseModel):
    png_b64: str
    width: int
    height: int
    source: Literal["browser", "desktop"]


class Observation(BaseModel):
    """Snapshot of the environment state used by the planner and verifier."""

    source: Literal["browser", "desktop"]
    url: str | None = None
    title: str | None = None
    active_app: str | None = None
    windows: list[str] = Field(default_factory=list)
    elements: list[UIElement] = Field(default_factory=list)
    text: str = ""  # visible text (DOM innerText or OCR), truncated
    screenshot: Screenshot | None = None
    screenshot_id: str | None = None
    fingerprint: str = ""  # hash of salient state, for change detection
    perception_layers: list[str] = Field(default_factory=list)  # which layers produced this
    warnings: list[str] = Field(default_factory=list)


class ComputerSession(ABC):
    kind: Literal["browser", "desktop"]
    capabilities: frozenset[str]  # e.g. {"navigate","click","type","scroll","screenshot","accessibility","ocr"}

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def observe(self, *, screenshot: bool = True, max_elements: int = 150) -> Observation: ...

    @abstractmethod
    async def screenshot(self) -> Screenshot: ...

    @abstractmethod
    async def click(
        self,
        *,
        ref: str | None = None,
        x: float | None = None,
        y: float | None = None,
        button: Literal["left", "right", "middle"] = "left",
        double: bool = False,
    ) -> None: ...

    @abstractmethod
    async def type_text(
        self, text: str, *, ref: str | None = None, clear: bool = False, submit: bool = False
    ) -> None: ...

    @abstractmethod
    async def press_keys(self, keys: str) -> None:
        """Key or chord, e.g. 'Enter', 'Control+A'."""

    @abstractmethod
    async def scroll(self, *, dx: float = 0, dy: float = 600, ref: str | None = None) -> None: ...

    async def drag(
        self,
        *,
        from_ref: str | None = None,
        to_ref: str | None = None,
        from_xy: tuple[float, float] | None = None,
        to_xy: tuple[float, float] | None = None,
    ) -> None:
        from app.core.errors import ComputerCapabilityUnsupported

        raise ComputerCapabilityUnsupported(f"{self.kind} session does not support drag")

    async def health(self) -> tuple[bool, str]:
        return True, "ok"


@runtime_checkable
class ComputerManagerProtocol(Protocol):
    """What the rest of the app uses from the process-wide computer manager.

    ``app.computer.manager.ComputerManager`` is the production implementation. The runtime
    (``TaskManager``), the composition root and the system API are typed against this
    protocol so tests can pass lightweight fakes and callers don't depend on the concrete class.
    """

    async def browser(self, task_id: str | None) -> BrowserSession:
        """The task's browser session, started (or restarted after a crash) on demand."""
        ...

    def get_browser(self, task_id: str | None) -> BrowserSession | None:
        """The task's existing browser session without starting one."""
        ...

    def desktop(self) -> DesktopSession | None:
        """The shared desktop session, or None when the host supports no desktop capability."""
        ...

    def latest_screenshot(self, task_id: str | None) -> Screenshot | None: ...

    async def release(self, task_id: str | None) -> None:
        """Close and forget the task's browser session (no-op if none)."""
        ...

    async def probe_browser(self, *, force: bool = False) -> tuple[bool, str]: ...

    def status(self) -> dict[str, dict[str, Any]]:
        """Cheap synchronous availability report (``/api/system/status``)."""
        ...

    async def shutdown(self) -> None: ...
