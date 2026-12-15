"""Builds the model-facing observation for each step."""

from __future__ import annotations

import base64
from typing import Any

from app.core.events import EventBus
from app.observability.logging import get_logger
from app.security.injection import detect_injection, wrap_untrusted
from app.security.sandbox import PathGuard

log = get_logger(__name__)


class Observer:
    def __init__(self, *, computer: Any, path_guard: PathGuard, bus: EventBus, save_png: Any) -> None:
        self.computer = computer
        self.path_guard = path_guard
        self.bus = bus
        self.save_png = save_png  # async (raw: bytes, task_id, source, meta) -> screenshot_id
        self._last_fp: dict[str, str] = {}

    async def observe(self, task_id: str, environment: str) -> tuple[str, dict[str, Any]]:
        if environment == "browser" and self.computer is not None:
            session = await self.computer.browser(task_id)
            return await self._from_session(task_id, session, "browser")
        if environment == "desktop" and self.computer is not None:
            desk = self.computer.desktop()
            if desk is None:
                return "(desktop environment unavailable on this host)", {}
            return await self._from_session(task_id, desk, "desktop")
        return self._workspace(), {}

    async def _from_session(self, task_id: str, session: Any, source: str) -> tuple[str, dict[str, Any]]:
        obs = await session.observe(screenshot=True, max_elements=120)
        screenshot_id = None
        if obs.screenshot is not None:
            try:
                screenshot_id = await self.save_png(
                    base64.b64decode(obs.screenshot.png_b64), task_id, source, {"url": obs.url, "title": obs.title}
                )
            except Exception:
                log.warning("observation_screenshot_save_failed", task_id=task_id, exc_info=True)
        changed = self._last_fp.get(task_id) != obs.fingerprint
        self._last_fp[task_id] = obs.fingerprint
        extra = [e.name for e in obs.elements]
        if source == "desktop":  # window titles and app names are screen content too
            extra += [*obs.windows, obs.active_app or ""]
        injection = detect_injection(obs.text) + [h for t in extra for h in detect_injection(t)][:5]
        self.bus.publish(
            "task.observation",
            task_id,
            url=obs.url,
            title=obs.title,
            screenshot_id=screenshot_id,
            active_app=obs.active_app,
        )
        render = self._desktop_text if source == "desktop" else self._browser_text
        text = render(obs, changed, source)
        return text, {
            "screenshot_id": screenshot_id,
            "url": obs.url,
            "title": obs.title,
            "fingerprint": obs.fingerprint,
            "injection": injection,
        }

    @staticmethod
    def _element_lines(obs: Any, *, with_position: bool) -> list[str]:
        els = []
        for e in obs.elements[:120]:
            label = (e.name or "").replace("\n", " ")[:80]
            val = f" value={e.value[:40]!r}" if e.value else ""
            flags = [k for k in ("secure", "disabled", "focused", "in_dialog") if e.attributes.get(k) == "true"]
            if with_position and e.bbox is not None:
                cx, cy = e.bbox.center
                flags.append(f"at {cx:.0f},{cy:.0f}")
            if not e.interactive:
                flags.append("static")
            els.append(f"[{e.ref}] {e.role} {label!r}{val}" + (f" ({', '.join(flags)})" if flags else ""))
        return els

    def _browser_text(self, obs: Any, changed: bool, source: str) -> str:
        lines = []
        if obs.url:
            lines.append(f"URL: {obs.url}")
        if obs.title:
            lines.append(f"Title: {obs.title}")
        if obs.active_app:
            lines.append(f"Active app: {obs.active_app}")
        lines.append(f"State changed since last observation: {'yes' if changed else 'no'}")
        if obs.warnings:
            lines.append("Warnings: " + "; ".join(obs.warnings))
        els = []
        for e in obs.elements[:120]:
            label = (e.name or "").replace("\n", " ")[:80]
            val = f" value={e.value[:40]!r}" if e.value else ""
            els.append(f"[{e.ref}] {e.role} {label!r}{val}{'' if e.interactive else ' (static)'}")
        body = "ELEMENTS:\n" + "\n".join(els) + "\n\nVISIBLE TEXT:\n" + obs.text[:3500]
        lines.append(wrap_untrusted(body, source=obs.url or source, max_chars=9000))
        return "\n".join(lines)

    def _desktop_text(self, obs: Any, changed: bool, source: str = "desktop") -> str:
        """Desktop: everything read from the screen (app/window names, labels, text) is untrusted."""
        lines = ["Environment: desktop (the user's real screen)"]
        if obs.display is not None:
            lines.append(f"Coordinates: {obs.display.describe()}. Prefer element refs over coordinates.")
        lines.append(f"Perception: {', '.join(obs.perception_layers) or 'none'}")
        lines.append(f"State changed since last observation: {'yes' if changed else 'no'}")
        if obs.warnings:
            lines.append("Warnings: " + "; ".join(obs.warnings))
        body = (
            f"ACTIVE APP: {obs.active_app or 'unknown'}\n"
            + "WINDOWS: "
            + "; ".join(w[:80] for w in obs.windows[:15])
            + "\n\nELEMENTS (focused window):\n"
            + ("\n".join(self._element_lines(obs, with_position=True)) or "(none)")
            + "\n\nVISIBLE TEXT:\n"
            + obs.text[:3000]
        )
        lines.append(wrap_untrusted(body, source="desktop screen", max_chars=10000))
        return "\n".join(lines)

    def _workspace(self) -> str:
        root = self.path_guard.default_root
        entries = []
        try:
            for i, p in enumerate(sorted(root.rglob("*"))):
                if i >= 60:
                    entries.append("...")
                    break
                rel = p.relative_to(root)
                if any(part.startswith(".aura_trash") for part in rel.parts):
                    continue
                entries.append(f"{rel}{'/' if p.is_dir() else ''}")
        except OSError as e:
            return f"(could not list workspace: {e})"
        others = [str(r) for r in self.path_guard.roots[1:]]
        extra = (
            "\nOTHER ALLOWED FOLDERS (use absolute paths to put files there): " + ", ".join(others) if others else ""
        )
        return f"WORKSPACE ROOT: {root}{extra}\nFILES:\n" + ("\n".join(entries) or "(empty)")
