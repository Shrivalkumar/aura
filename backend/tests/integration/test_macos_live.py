"""Live macOS desktop checks. Skipped unless AURA_MACOS_LIVE=1 on a Mac with the macos extra.

WARNING: ``test_live_input_roundtrip`` moves the real pointer and types into a new TextEdit
document. Run it only when you are not using the machine, with AURA_DESKTOP_HOST_CONTROL
semantics in mind (the test opts in explicitly). Park the pointer in the top-left corner
to trigger the failsafe at any time.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from app.computer.desktop.macos import pyobjc_available
from app.computer.desktop.session import DesktopSession
from app.security.killswitch import KillSwitch
from tests.macos_fakes import make_settings

pytestmark = [
    pytest.mark.macos_live,
    pytest.mark.skipif(os.environ.get("AURA_MACOS_LIVE") != "1", reason="set AURA_MACOS_LIVE=1 to run"),
    pytest.mark.skipif(sys.platform != "darwin" or not pyobjc_available(), reason="macOS with pyobjc only"),
]


async def test_live_read_only_probe(tmp_path: Path) -> None:
    s = DesktopSession(settings=make_settings(tmp_path))
    info = s.status_info()
    assert info["platform"] == "macos"
    assert s.frontmost() is not None
    obs = await s.observe()
    assert obs.display is not None
    if info["screen_recording"]:
        assert obs.screenshot is not None
    if info["accessibility"]:
        assert "accessibility" in obs.perception_layers


async def test_live_input_roundtrip(tmp_path: Path) -> None:
    ks = KillSwitch()
    s = DesktopSession(settings=make_settings(tmp_path, desktop_host_control=True), killswitch=ks)
    if "type" not in s.capabilities:
        pytest.skip(f"input not available: {s.detail}")
    app = await s.open_app("TextEdit")
    assert app is not None and app.name == "TextEdit"
    await s.press_keys("cmd+n")
    await s.type_text("AURA live test")
    focused = s.focused_element()
    assert focused is not None and focused.value and "AURA live test" in focused.value
