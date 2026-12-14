"""macOS desktop backend with Quartz/AX mocked: capability honesty, Retina mapping, input, failsafe."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.computer.base import DisplayGeometry
from app.computer.desktop.keys import parse_chord
from app.computer.desktop.macos import FAILSAFE_REASON, MAC_INPUT_CAPS
from app.core.errors import ComputerCapabilityUnsupported, EmergencyStopActive, ValidationFailure
from app.security.killswitch import KillSwitch
from tests.macos_fakes import FakeHost, make_session, make_settings, node

# ----------------------------------------------------------------------------- capabilities


def test_no_opt_in_hides_input_but_keeps_observation(tmp_path: Path) -> None:
    s = make_session(FakeHost(), make_settings(tmp_path))
    assert not (MAC_INPUT_CAPS & s.capabilities)
    assert {"screenshot", "accessibility", "active_window", "windows"} <= s.capabilities
    assert "AURA_DESKTOP_HOST_CONTROL" in s.detail


def test_opt_in_with_permissions_advertises_input(tmp_path: Path) -> None:
    s = make_session(FakeHost(), make_settings(tmp_path, desktop_host_control=True))
    assert s.capabilities >= MAC_INPUT_CAPS


def test_sandboxed_counts_as_opt_in(tmp_path: Path) -> None:
    s = make_session(FakeHost(), make_settings(tmp_path, sandboxed=True))
    assert s.capabilities >= MAC_INPUT_CAPS


def test_missing_accessibility_hides_input_and_explains(tmp_path: Path) -> None:
    s = make_session(FakeHost(ax=False), make_settings(tmp_path, desktop_host_control=True))
    assert not (MAC_INPUT_CAPS & s.capabilities) and "accessibility" not in s.capabilities
    assert "Accessibility permission not granted" in s.detail
    assert "Privacy & Security → Accessibility" in s.detail


def test_missing_screen_recording_hides_screenshot(tmp_path: Path) -> None:
    s = make_session(FakeHost(screen=False), make_settings(tmp_path, desktop_host_control=True))
    assert "screenshot" not in s.capabilities
    assert "Screen Recording permission not granted" in s.detail
    assert s.capabilities >= MAC_INPUT_CAPS  # input doesn't need screen recording


async def test_actions_raise_with_instruction_when_unavailable(tmp_path: Path) -> None:
    host = FakeHost(ax=False, screen=False)
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    with pytest.raises(ComputerCapabilityUnsupported, match="Accessibility permission not granted"):
        await s.click(x=10, y=10)
    with pytest.raises(ComputerCapabilityUnsupported, match="Screen Recording"):
        await s.screenshot()
    s2 = make_session(FakeHost(), make_settings(tmp_path))
    with pytest.raises(ComputerCapabilityUnsupported, match="AURA_DESKTOP_HOST_CONTROL"):
        await s2.type_text("hi")
    assert host.events == []


async def test_permission_granted_at_runtime_is_picked_up(tmp_path: Path) -> None:
    host = FakeHost(ax=False)
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    assert "click" not in s.capabilities
    host.ax = True
    await s.click(x=100, y=100)  # _require re-probes before refusing
    assert "click" in s.capabilities and host.events


def test_status_info_reports_permissions(tmp_path: Path) -> None:
    s = make_session(FakeHost(ax=False), make_settings(tmp_path))
    info = s.status_info()
    assert info["platform"] == "macos"
    assert info["accessibility"] is False and info["screen_recording"] is True
    assert info["host_control"] is False
    assert info["python"]


# ----------------------------------------------------------------------------- Retina coordinates


def test_display_geometry_math() -> None:
    g = DisplayGeometry(width_pt=1470, height_pt=956, backing_scale=2.0, image_width=735, image_height=478)
    assert g.to_points(100, 50) == (200, 100)
    assert g.to_image(200, 100) == (100, 50)
    assert "735x478" in g.describe()
    assert DisplayGeometry(width_pt=1470, height_pt=956).to_points(5, 6) == (5, 6)


async def test_retina_screenshot_is_brought_to_points(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    shot = await s.screenshot()
    assert (shot.width, shot.height) == (1470, 956)  # 2940x1912 px captured, downscaled to points
    await s.click(x=100, y=50)
    assert ("mouse", "down", 100, 50, "left", 1) in host.events


async def test_downscaled_screenshot_coordinates_map_to_points(tmp_path: Path) -> None:
    host = FakeHost(nodes=[node("AXButton", "Bold", (200, 100, 40, 20))])
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True), max_side=735)
    obs = await s.observe()
    assert obs.screenshot is not None and obs.screenshot.width == 735
    assert obs.display is not None and obs.display.image_to_points == (2.0, 2.0)
    el = obs.elements[0]
    assert el.bbox is not None and (el.bbox.x, el.bbox.y, el.bbox.width) == (100, 50, 20)  # image space
    await s.click(x=110, y=55)  # center of the element as the model saw it
    assert ("mouse", "down", 220, 110, "left", 1) in host.events
    host.events.clear()
    await s.click(ref=el.ref)  # refs use the AX frame in points directly
    assert ("mouse", "down", 220, 110, "left", 1) in host.events


async def test_click_outside_screen_is_rejected(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    with pytest.raises(ValidationFailure):
        await s.click(x=5000, y=10)
    assert not [e for e in host.events if e[0] == "mouse"]


# ----------------------------------------------------------------------------- accessibility perception


async def test_observe_builds_bounded_refs_and_hides_secure_values(tmp_path: Path) -> None:
    host = FakeHost(
        nodes=[
            node("AXWindow", "Doc"),
            node("AXGroup"),
            node("AXButton", "Bold", (10, 10, 20, 20)),
            node("AXSecureTextField", "Password", (10, 40, 100, 20), value="hunter2", secure=True),
            node("AXStaticText", "", (10, 70, 100, 20), value="Hello world"),
            node("AXTextField", "", (10, 100, 100, 20), placeholder="Search", subrole="AXSearchField", value="q"),
        ]
    )
    s = make_session(host, make_settings(tmp_path))
    obs = await s.observe(max_elements=10)
    refs = {e.ref: e for e in obs.elements}
    assert list(refs) == ["e1", "e2", "e3", "e4"]  # window/group containers skipped
    assert refs["e1"].role == "button" and refs["e1"].interactive
    pw = refs["e2"]
    assert pw.attributes["secure"] == "true" and pw.value is None
    assert "hunter2" not in obs.model_dump_json()
    assert refs["e3"].role == "text" and refs["e3"].name == "Hello world"
    assert refs["e4"].role == "searchbox" and refs["e4"].name == "Search"
    assert "Hello world" in obs.text
    assert obs.active_app and "TextEdit" in obs.active_app
    assert "accessibility" in obs.perception_layers and len(obs.fingerprint) == 64
    obs2 = await s.observe(max_elements=2)
    assert len(obs2.elements) == 2


async def test_observe_without_permissions_warns_precisely(tmp_path: Path) -> None:
    s = make_session(FakeHost(ax=False, screen=False), make_settings(tmp_path))
    obs = await s.observe()
    assert obs.screenshot is None and obs.elements == []
    joined = " ".join(obs.warnings)
    assert "Screen Recording permission not granted" in joined and "Accessibility permission not granted" in joined


async def test_frameless_ref_uses_axpress(tmp_path: Path) -> None:
    host = FakeHost(nodes=[node("AXMenuBarItem", "File", None, actions=("AXPress",), handle="h-file")])
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    await s.observe(screenshot=False)
    await s.click(ref="e1")
    assert host.events == [("press", "h-file")]


# ----------------------------------------------------------------------------- input sequences


async def test_double_and_right_click(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    await s.screenshot()
    await s.click(x=10, y=20, double=True)
    downs = [e for e in host.events if e[1] == "down"]
    assert [d[5] for d in downs] == [1, 2]
    host.events.clear()
    await s.click(x=10, y=20, button="right")
    assert ("mouse", "down", 10, 20, "right", 1) in host.events


async def test_key_chord_events_and_flags(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    await s.press_keys("Shift+Cmd+T")
    cmd, shift = 0x100000, 0x20000
    assert host.events == [
        ("key", 55, True, cmd),
        ("key", 56, True, cmd | shift),
        ("key", 17, True, cmd | shift),
        ("key", 17, False, cmd | shift),
        ("key", 56, False, cmd),
        ("key", 55, False, 0),
    ]


def test_chord_parsing() -> None:
    assert str(parse_chord("Command+Option+Escape")) == "option+cmd+escape"
    assert parse_chord("Enter").key == "return"
    assert parse_chord("delete").key == "backspace"
    for bad in ("", "cmd+", "a+b", "cmd", "x;rm"):
        with pytest.raises(ValidationFailure):
            parse_chord(bad)


async def test_typing_unicode_and_newlines(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    await s.type_text("héllo\nwörld")
    texts = [e for e in host.events if e[0] in ("text",)]
    assert texts == [("text", "héllo"), ("text", "wörld")]
    assert ("key", 36, True, 0) in host.events  # newline -> Return


async def test_scroll_and_drag(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    await s.screenshot()
    await s.scroll(dy=300, x=50, y=60)
    assert ("mouse", "move", 50, 60, "left", 1) in host.events
    assert sum(e[2] for e in host.events if e[0] == "scroll") == 300
    host.events.clear()
    await s.drag(from_xy=(10, 10), to_xy=(110, 210))
    kinds = [e[1] for e in host.events if e[0] == "mouse"]
    assert kinds[0] == "move" and kinds[1] == "down" and kinds[-1] == "up" and "drag" in kinds


# ----------------------------------------------------------------------------- failsafe


async def test_failsafe_corner_aborts_and_engages_killswitch(tmp_path: Path) -> None:
    ks = KillSwitch()
    host = FakeHost(cursor=(1.0, 2.0))
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True), killswitch=ks)
    with pytest.raises(EmergencyStopActive, match="failsafe"):
        await s.click(x=500, y=500)
    assert ks.engaged and ks.status()["reason"] == FAILSAFE_REASON
    assert host.events == []
    host.cursor = (600.0, 600.0)
    with pytest.raises(EmergencyStopActive):  # stays refused until the user releases the switch
        await s.type_text("x")
    ks.release()
    await s.type_text("x")
    assert host.events == [("text", "x")]


async def test_failsafe_interrupts_long_typing(tmp_path: Path) -> None:
    ks = KillSwitch()
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True), killswitch=ks)
    original = host.unicode_event

    def type_then_corner(text: str) -> None:
        original(text)
        host.cursor = (0.0, 0.0)  # user slams the pointer into the corner mid-typing

    host.unicode_event = type_then_corner  # type: ignore[method-assign]
    with pytest.raises(EmergencyStopActive):
        await s.type_text("a" * 100)
    assert len([e for e in host.events if e[0] == "text"]) == 1 and ks.engaged


async def test_moving_into_failsafe_corner_is_refused(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    await s.screenshot()
    with pytest.raises(ValidationFailure, match="failsafe"):
        await s.click(x=1, y=1)
    assert host.events == []


async def test_open_app_validates_name(tmp_path: Path) -> None:
    host = FakeHost()
    s = make_session(host, make_settings(tmp_path, desktop_host_control=True))
    with pytest.raises(ValidationFailure):
        await s.open_app("TextEdit; rm -rf /")
    app = await s.open_app("TextEdit")
    assert host.opened == ["TextEdit"] and app is not None and app.name == "TextEdit"
