from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.computer.base import BBox, Observation, Screenshot, UIElement
from app.core.errors import NotFoundError, ValidationFailure
from app.perception.accessibility import is_interactive_role, normalize_role, parse_aria_snapshot
from app.perception.diff import diff_observations, pixel_change_ratio
from app.perception.grounding import element_at, find_element, ground
from app.perception.ocr import OCREngine, OCRLine, lines_to_text
from app.perception.screenshots import (
    decode_png,
    downscale,
    downscale_screenshot,
    encode_png,
    load_screenshot,
    save_screenshot,
)


def _shot(color: str = "white", box: bool = False, size: tuple[int, int] = (200, 100)) -> Screenshot:
    img = Image.new("RGB", size, color)
    if box:
        ImageDraw.Draw(img).rectangle([0, 0, size[0] // 2, size[1]], fill="black")
    return Screenshot(png_b64=encode_png(img), width=size[0], height=size[1], source="browser")


def test_png_roundtrip_and_downscale() -> None:
    img = Image.new("RGB", (2000, 1000), "red")
    back = decode_png(encode_png(img))
    assert back.size == (2000, 1000)
    small = downscale(back, 500)
    assert small.size == (500, 250)
    assert downscale(small, 1000).size == (500, 250)  # never upscales
    shot = downscale_screenshot(Screenshot(png_b64=encode_png(img), width=2000, height=1000, source="desktop"), 400)
    assert (shot.width, shot.height) == (400, 200)


def test_decode_invalid_png() -> None:
    with pytest.raises(ValidationFailure):
        decode_png("not base64 !!")


def test_save_and_load_screenshot(tmp_path: Path) -> None:
    saved = save_screenshot(_shot(), tmp_path)
    assert Path(saved.path).is_file()
    assert saved.path.startswith(str(tmp_path / "screenshots"))
    assert saved.size_bytes > 0
    assert load_screenshot(saved.id, tmp_path)[:4] == b"\x89PNG"
    with pytest.raises(ValidationFailure):
        save_screenshot(_shot(), tmp_path, screenshot_id="../evil")
    with pytest.raises(ValidationFailure):
        load_screenshot("../../etc/passwd", tmp_path)
    with pytest.raises(NotFoundError):
        load_screenshot("missing", tmp_path)


def test_normalize_role() -> None:
    assert normalize_role(tag="a") == "link"
    assert normalize_role(tag="input", input_type="submit") == "button"
    assert normalize_role(tag="input", input_type="checkbox") == "checkbox"
    assert normalize_role(tag="input") == "textbox"
    assert normalize_role(tag="h2") == "heading"
    assert normalize_role("Push Button") == "button"
    assert normalize_role("AXTextField".lower()) == "axtextfield"  # unknown roles pass through
    assert normalize_role("textfield") == "textbox"
    assert is_interactive_role("link") and not is_interactive_role("heading")


def test_parse_aria_snapshot() -> None:
    snap = """- heading "Welcome \\"home\\"" [level=1]
- link "Docs":
  - /url: /docs
- textbox "Email": me@example.com
- button "Buy now" [disabled]
- list:
  - listitem: First
- text: Plain words
"""
    nodes = parse_aria_snapshot(snap)
    roles = [n.role for n in nodes]
    assert roles == ["heading", "link", "textbox", "button", "list", "listitem", "text"]
    assert nodes[0].name == 'Welcome "home"' and nodes[0].attributes == {"level": "1"}
    assert nodes[1].props == {"url": "/docs"}
    assert nodes[2].value == "me@example.com"
    assert nodes[3].attributes == {"disabled": "true"}
    assert nodes[5].depth == 1 and nodes[5].value == "First"
    assert nodes[6].name == "Plain words"


def _obs(**kw: object) -> Observation:
    els = [
        UIElement(ref="e1", role="heading", name="Checkout"),
        UIElement(
            ref="e2", role="textbox", name="Email address", interactive=True, attributes={"placeholder": "you@x"}
        ),
        UIElement(
            ref="e3", role="button", name="Buy now", interactive=True, bbox=BBox(x=10, y=10, width=80, height=30)
        ),
        UIElement(ref="e4", role="link", name="Continue shopping", interactive=True),
        UIElement(ref="e5", role="button", name="Search", interactive=True),
    ]
    data: dict[str, object] = {"source": "browser", "elements": els}
    data.update(kw)
    return Observation.model_validate(data)


def test_find_element_lexical() -> None:
    obs = _obs()
    top = find_element(obs, "the buy now button")
    assert top[0][0].ref == "e3" and top[0][1] > 0.9
    assert find_element(obs, "email field")[0][0].ref == "e2"
    assert find_element(obs, "continue shoping link")[0][0].ref == "e4"  # typo tolerated
    assert find_element(obs, "xylophone") == []
    assert all(el.interactive for el, _ in find_element(obs, "checkout", interactive_only=True))


def test_element_at_and_ground_with_vision() -> None:
    obs = _obs(screenshot=_shot())
    assert element_at(obs, 20, 20).ref == "e3"  # type: ignore[union-attr]
    assert element_at(obs, 500, 500) is None

    async def fake_vlm(shot: Screenshot, desc: str) -> BBox | None:
        return BBox(x=15, y=15, width=10, height=10)

    import asyncio

    el, bbox, method = asyncio.run(ground(obs, "the purple gizmo", vision=fake_vlm))
    assert method == "vision" and el is not None and el.ref == "e3" and bbox is not None
    el, _, method = asyncio.run(ground(obs, "buy now"))
    assert method == "lexical" and el is not None and el.ref == "e3"


def test_diff_detects_changes() -> None:
    a = Observation(source="browser", url="http://x/1", text="Count: 0\nHello", fingerprint="a", screenshot=_shot())
    b = Observation(
        source="browser", url="http://x/1", text="Count: 1\nHello", fingerprint="b", screenshot=_shot(box=True)
    )
    d = diff_observations(a, b)
    assert d.changed and d.fingerprint_changed and d.text_changed and not d.url_changed
    assert "Count: 1" in d.added_lines and "Count: 0" in d.removed_lines
    assert d.pixel_change_ratio is not None and 0.4 < d.pixel_change_ratio < 0.6
    same = diff_observations(a, a)
    assert not same.changed and same.summary == "no change detected"
    assert pixel_change_ratio(_shot(), _shot()) == 0.0


def test_ocr_helpers() -> None:
    eng = OCREngine()
    ok, detail = eng.status()
    assert ok == eng.available()
    assert detail
    lines = [
        OCRLine(ref="o2", role="text", name="second", bbox=BBox(x=0, y=50, width=10, height=10), source="ocr"),
        OCRLine(ref="o1", role="text", name="first", bbox=BBox(x=0, y=0, width=10, height=10), source="ocr"),
    ]
    assert lines_to_text(lines) == "first\nsecond"
