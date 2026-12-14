from __future__ import annotations

import sys

import pytest

from app.computer.desktop.session import INPUT_CAPS, DesktopSession
from app.computer.manager import ComputerManager
from app.config.settings import Settings
from app.core.errors import BackendUnavailable, CapabilityUnsupported


async def test_desktop_observe_matches_capabilities() -> None:
    s = DesktopSession(max_screenshot_side=800)
    if "screenshot" not in s.capabilities:
        with pytest.raises(CapabilityUnsupported):
            await s.screenshot()
        obs = await s.observe()
        assert obs.screenshot is None and obs.warnings
        return
    try:
        obs = await s.observe()
    except BackendUnavailable as exc:  # e.g. no screen-recording permission / no display server
        pytest.skip(f"desktop screenshot not permitted here: {exc.message}")
    assert obs.source == "desktop" and obs.screenshot is not None
    assert max(obs.screenshot.width, obs.screenshot.height) <= 800
    assert len(obs.fingerprint) == 64
    if sys.platform == "darwin":
        assert not (INPUT_CAPS & s.capabilities)
        with pytest.raises(CapabilityUnsupported):
            await s.press_keys("Enter")


def test_manager_desktop_status_is_honest(settings: Settings) -> None:
    m = ComputerManager(settings)
    st = m.status()["desktop"]
    d = m.desktop()
    assert st["available"] == (d is not None)
    if d is not None:
        assert sorted(d.capabilities) == st["capabilities"]
    if sys.platform == "darwin":
        assert not (INPUT_CAPS & set(st["capabilities"]))
