from __future__ import annotations

import sys

import pytest

from app.computer.desktop.session import INPUT_CAPS, DesktopSession, detect_capabilities, to_xdotool_keys
from app.core.errors import CapabilityUnsupported, ValidationFailure


def test_linux_without_display_has_nothing() -> None:
    caps, detail = detect_capabilities("linux", {})
    assert caps == frozenset() and "DISPLAY" in detail


def test_linux_with_display_and_xdotool(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/xdotool" if name == "xdotool" else None)
    caps, _ = detect_capabilities("linux", {"DISPLAY": ":0"})
    assert caps >= INPUT_CAPS


def test_linux_with_display_without_xdotool(monkeypatch: pytest.MonkeyPatch) -> None:
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: None)
    caps, detail = detect_capabilities("linux", {"DISPLAY": ":0"})
    assert not (INPUT_CAPS & caps) and "xdotool" in detail


def test_macos_without_pyobjc_never_claims_input() -> None:
    # detect_capabilities is the fallback path used when the pyobjc backend is not installed
    caps, detail = detect_capabilities("darwin", {})
    assert not (INPUT_CAPS & caps)
    assert "macos extra" in detail


def test_key_translation() -> None:
    assert to_xdotool_keys("Control+Shift+T") == "ctrl+shift+T"
    assert to_xdotool_keys("Enter") == "Return"
    with pytest.raises(ValidationFailure):
        to_xdotool_keys("a;rm -rf")


async def test_current_host_session_is_honest() -> None:
    s = DesktopSession()
    if "click" not in s.capabilities:
        with pytest.raises(CapabilityUnsupported):
            await s.click(x=1, y=1)
        with pytest.raises(CapabilityUnsupported):
            await s.type_text("hi")
    if sys.platform == "darwin":  # no settings => no AURA_DESKTOP_HOST_CONTROL opt-in => never input
        assert not (INPUT_CAPS & s.capabilities)
    ok, detail = await s.health()
    assert ok == s.available and detail
