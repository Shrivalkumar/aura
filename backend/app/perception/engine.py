"""PerceptionEngine: combines perception layers into one Observation.

Order of preference:
1. accessibility / DOM — provided by the session's own ``observe()`` (browser);
2. OCR — added for desktop sessions, or for browser pages whose DOM yields
   little text (canvas apps, images of text);
3. vision — optional, only via a caller-supplied ``VisionGrounder`` used for
   grounding (``locate``); the engine never calls an LLM itself.
"""

from __future__ import annotations

import contextlib

from app.computer.base import BBox, ComputerSession, Observation, UIElement
from app.core.errors import AuraError, BackendUnavailable
from app.perception.grounding import VisionGrounder, find_element, ground
from app.perception.ocr import OCREngine, lines_to_text


class PerceptionEngine:
    def __init__(
        self,
        *,
        ocr: OCREngine | None = None,
        vision: VisionGrounder | None = None,
        min_dom_text_chars: int = 40,
        max_text_chars: int = 8000,
    ) -> None:
        self.ocr = ocr if ocr is not None else OCREngine()
        self.vision = vision
        self.min_dom_text_chars = min_dom_text_chars
        self.max_text_chars = max_text_chars

    def should_ocr(self, obs: Observation, *, force: bool = False) -> bool:
        if obs.screenshot is None or not self.ocr.available():
            return False
        if force or obs.source == "desktop":
            return True
        return len(obs.text.strip()) < self.min_dom_text_chars

    async def perceive(
        self, session: ComputerSession, *, screenshot: bool = True, force_ocr: bool = False, max_elements: int = 150
    ) -> Observation:
        want_shot = screenshot or session.kind == "desktop" or force_ocr
        obs = await session.observe(screenshot=want_shot, max_elements=max_elements)
        if obs.screenshot is None and self.ocr.available() and len(obs.text.strip()) < self.min_dom_text_chars:
            # Little DOM text: grab a screenshot so the OCR layer can read the page.
            with contextlib.suppress(AuraError):
                obs.screenshot = await session.screenshot()
        if self.should_ocr(obs, force=force_ocr):
            await self.add_ocr(obs)
        remember = getattr(session, "remember_observation", None)
        if callable(remember):
            remember(obs)
        if not screenshot and session.kind != "desktop":
            obs.screenshot = None
        return obs

    async def add_ocr(self, obs: Observation) -> Observation:
        if obs.screenshot is None:
            return obs
        try:
            lines = await self.ocr.recognize(obs.screenshot)
        except BackendUnavailable as exc:
            obs.warnings.append(f"ocr unavailable: {exc.message}")
            return obs
        obs.elements.extend(UIElement.model_validate(line.model_dump(exclude={"confidence"})) for line in lines)
        ocr_text = lines_to_text(lines)
        if ocr_text:
            sep = "\n[ocr]\n" if obs.text.strip() else ""
            obs.text = (obs.text + sep + ocr_text)[: self.max_text_chars]
        if "ocr" not in obs.perception_layers:
            obs.perception_layers.append("ocr")
        return obs

    async def locate(self, obs: Observation, description: str) -> tuple[UIElement | None, BBox | None, str]:
        el, bbox, method = await ground(obs, description, vision=self.vision)
        if method == "vision" and "vision" not in obs.perception_layers:
            obs.perception_layers.append("vision")
        return el, bbox, method

    @staticmethod
    def candidates(obs: Observation, description: str, limit: int = 5) -> list[tuple[UIElement, float]]:
        return find_element(obs, description, limit=limit)


__all__ = ["PerceptionEngine"]
