from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.computer.browser.session import BrowserSession
from app.config.settings import Settings
from app.perception.engine import PerceptionEngine
from app.perception.ocr import OCREngine
from tests.fixtures.web.server import LocalServer

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not OCREngine.installed(), reason="rapidocr-onnxruntime not installed"),
]


@pytest.fixture(scope="module")
def server() -> Iterator[LocalServer]:
    with LocalServer() as srv:
        yield srv


async def test_ocr_reads_rendered_canvas(settings: Settings, server: LocalServer) -> None:
    session = BrowserSession(settings)
    await session.start()
    try:
        await session.navigate(server.url("canvas.html"))
        shot = await session.screenshot()
        lines = await OCREngine().recognize(shot)
        text = " ".join(line.name for line in lines).upper()
        assert "AURA" in text and "42" in text
        assert all(line.source == "ocr" and line.bbox is not None for line in lines)

        engine = PerceptionEngine()
        obs = await engine.perceive(session, screenshot=False)
        assert "ocr" in obs.perception_layers  # DOM had no text, OCR layer kicked in
        assert "AURA" in obs.text.upper()
        assert obs.screenshot is None  # caller did not ask for the screenshot
        el, _, method = await engine.locate(obs, "HELLO AURA 42")
        assert method == "lexical" and el is not None and el.source == "ocr"

        await session.navigate(server.url("form.html"))
        obs2 = await engine.perceive(session, screenshot=False)
        assert "ocr" not in obs2.perception_layers  # enough DOM text
    finally:
        await session.close()
