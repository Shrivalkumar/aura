"""Escalation matrix for desktop input on the user's real Mac (Quartz/AX mocked)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.config.settings import Settings
from app.core.errors import PermissionDenied
from app.security.killswitch import KillSwitch
from app.security.permissions import Permission, parse_levels
from app.security.policy import PolicyEngine
from app.tools.base import Tool
from app.tools.desktop.risk import chord_reason, open_app_reasons, protected_app
from app.tools.desktop.tools import (
    DesktopClick,
    DesktopDrag,
    DesktopOpenApp,
    DesktopPressKeys,
    DesktopScroll,
    DesktopType,
    build_desktop_tools,
)
from tests.macos_fakes import CHROME, FINDER, TERMINAL, FakeHost, make_ctx, make_session, make_settings, node

S = Permission.SENSITIVE


def _setup(tmp_path: Path, host: FakeHost, **settings_kw: Any) -> tuple[Any, Settings]:
    settings = make_settings(tmp_path, desktop_host_control=True, **settings_kw)
    session = make_session(host, settings)
    return make_ctx(session, settings), settings


async def _observed(tmp_path: Path, host: FakeHost, **kw: Any) -> Any:
    ctx, _ = _setup(tmp_path, host, **kw)
    await ctx.computer.desktop().observe(screenshot=True)
    return ctx


def perms(tool: Tool, ctx: Any, **args: Any) -> frozenset[Permission]:
    out = frozenset(tool.permissions_for(tool.Input(**args), ctx))
    assert out >= tool.spec.permissions  # escalation only, never reduction
    return out


BENIGN = [node("AXButton", "Bold", (10, 10, 40, 20)), node("AXTextArea", "", (10, 50, 400, 300), value="")]


# ----------------------------------------------------------------------------- baseline


async def test_benign_input_is_execute_only(tmp_path: Path) -> None:
    host = FakeHost(nodes=BENIGN, hit=BENIGN[0], focused=BENIGN[1])
    ctx = await _observed(tmp_path, host)
    assert perms(DesktopClick(), ctx, ref="e1") == {Permission.EXECUTE}
    assert perms(DesktopClick(), ctx, x=30, y=20) == {Permission.EXECUTE}
    assert perms(DesktopType(), ctx, text="hello") == {Permission.EXECUTE}
    assert perms(DesktopType(), ctx, ref="e2", text="hello") == {Permission.EXECUTE}
    assert perms(DesktopPressKeys(), ctx, keys="cmd+b") == {Permission.EXECUTE}
    assert perms(DesktopScroll(), ctx, dy=200) == {Permission.EXECUTE}


async def test_policy_auto_allows_execute_but_never_sensitive(tmp_path: Path) -> None:
    host = FakeHost(nodes=[*BENIGN, node("AXButton", "Send", (100, 10, 40, 20))], hit=BENIGN[0])
    ctx = await _observed(tmp_path, host)
    policy = PolicyEngine(parse_levels(["READ", "WRITE", "EXECUTE"]), KillSwitch())
    tool = DesktopClick()
    assert policy.evaluate(tool, tool.Input(ref="e1"), ctx).decision == "allow"
    d = policy.evaluate(tool, tool.Input(ref="e3"), ctx)
    assert d.decision == "needs_approval" and "SENSITIVE" in d.permissions


# ----------------------------------------------------------------------------- labels


@pytest.mark.parametrize(
    "label",
    [
        "Send",
        "Buy Now",
        "Delete",
        "Move to Trash",
        "Sign In",
        "Allow",
        "Publish",
        "Confirm",
        "Transfer",
        "Shut Down…",
        "Lock Screen",
        "Force Quit…",
        "Log Out Jane…",
        "Don’t Save",
    ],
)
async def test_sensitive_labels(tmp_path: Path, label: str) -> None:
    host = FakeHost(nodes=[node("AXButton", label, (10, 10, 80, 20))])
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopClick(), ctx, ref="e1")


async def test_dialog_ok_button_is_sensitive(tmp_path: Path) -> None:
    host = FakeHost(
        nodes=[node("AXButton", "OK", (10, 10, 80, 20), in_dialog=True), node("AXButton", "OK", (10, 40, 80, 20))]
    )
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopClick(), ctx, ref="e1")
    assert S not in perms(DesktopClick(), ctx, ref="e2")


# ----------------------------------------------------------------------------- protected apps


async def test_terminal_frontmost_makes_any_input_sensitive(tmp_path: Path) -> None:
    host = FakeHost(app=TERMINAL, nodes=BENIGN, hit=BENIGN[0], focused=BENIGN[1])
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopType(), ctx, text="ls")
    assert S in perms(DesktopClick(), ctx, ref="e1")
    assert S in perms(DesktopPressKeys(), ctx, keys="tab")
    assert S in perms(DesktopScroll(), ctx, dy=100)


@pytest.mark.parametrize(
    "bundle",
    [
        "com.googlecode.iterm2",
        "dev.warp.Warp-Stable",
        "com.mitchellh.ghostty",
        "net.kovidgoyal.kitty",
        "com.github.wez.wezterm",
        "com.apple.ScriptEditor2",
        "com.apple.Automator",
        "com.apple.systempreferences",
        "com.apple.keychainaccess",
        "com.1password.1password",
        "com.bitwarden.desktop",
        "com.apple.ActivityMonitor",
        "com.apple.installer",
        "com.jetbrains.pycharm",
    ],
)
def test_protected_bundles(bundle: str) -> None:
    from app.computer.desktop.macos import AppInfo

    assert protected_app(AppInfo("Whatever", bundle, 1)) is not None


def test_protected_names_and_window_titles() -> None:
    assert protected_app(name="Alacritty") is not None
    assert protected_app(name="System Preferences") is not None
    assert protected_app(name="Terminal — zsh — 80×24") is not None
    assert protected_app(name="TextEdit") is None and protected_app(name="Google Chrome") is None


async def test_unknown_frontmost_app_fails_safe(tmp_path: Path) -> None:
    host = FakeHost(app=None, nodes=BENIGN, focused=BENIGN[1])
    ctx, _ = _setup(tmp_path, host)
    assert S in perms(DesktopType(), ctx, text="x")


async def test_aura_dashboard_focused_is_sensitive(tmp_path: Path) -> None:
    host = FakeHost(app=CHROME, title="AURA Console", nodes=BENIGN, hit=BENIGN[0], focused=BENIGN[1])
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopClick(), ctx, ref="e1")


async def test_click_into_security_agent_dialog_is_sensitive(tmp_path: Path) -> None:
    from app.computer.desktop.macos import AppInfo

    agent = AppInfo("SecurityAgent", "com.apple.SecurityAgent", 999)
    host = FakeHost(hit=node("AXButton", "Modify", (10, 10, 40, 20), pid=999), apps={999: agent})
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopClick(), ctx, x=30, y=20)


# ----------------------------------------------------------------------------- fail-safe targets


async def test_coordinate_click_without_element_is_sensitive(tmp_path: Path) -> None:
    host = FakeHost(nodes=[], hit=None)
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopClick(), ctx, x=300, y=300)


async def test_unknown_ref_is_sensitive(tmp_path: Path) -> None:
    ctx = await _observed(tmp_path, FakeHost(nodes=BENIGN))
    assert S in perms(DesktopClick(), ctx, ref="e99")


async def test_typing_with_unknown_focus_is_sensitive(tmp_path: Path) -> None:
    ctx = await _observed(tmp_path, FakeHost(nodes=BENIGN, focused=None))
    assert S in perms(DesktopType(), ctx, text="hello")


# ----------------------------------------------------------------------------- typing


async def test_secure_field_typing_is_sensitive(tmp_path: Path) -> None:
    pw = node("AXSecureTextField", "", (10, 10, 100, 20), secure=True)
    host = FakeHost(nodes=[pw], focused=pw)
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopType(), ctx, ref="e1", text="secret")
    assert S in perms(DesktopType(), ctx, text="secret")  # focused element is secure


async def test_return_and_newlines_are_sensitive(tmp_path: Path) -> None:
    ctx = await _observed(tmp_path, FakeHost(nodes=BENIGN, focused=BENIGN[1]))
    assert S in perms(DesktopType(), ctx, text="hi", submit=True)
    assert S in perms(DesktopType(), ctx, text="line1\nline2")
    assert S in perms(DesktopPressKeys(), ctx, keys="Return")
    assert S in perms(DesktopPressKeys(), ctx, keys="Enter")
    assert S in perms(DesktopPressKeys(), ctx, keys="cmd+enter")


# ----------------------------------------------------------------------------- chords


@pytest.mark.parametrize(
    "keys",
    [
        "cmd+q",
        "cmd+w",
        "cmd+delete",
        "cmd+backspace",
        "cmd+shift+delete",
        "cmd+option+esc",
        "cmd+shift+q",
        "ctrl+cmd+q",
        "cmd+space",
        "cmd+option+w",
    ],
)
async def test_dangerous_chords(tmp_path: Path, keys: str) -> None:
    ctx = await _observed(tmp_path, FakeHost(nodes=BENIGN, focused=BENIGN[1]))
    assert S in perms(DesktopPressKeys(), ctx, keys=keys)


def test_harmless_chords() -> None:
    from app.computer.desktop.keys import parse_chord

    for keys in ("cmd+c", "cmd+v", "cmd+z", "tab", "escape", "shift+cmd+t", "backspace"):
        assert chord_reason(parse_chord(keys)) is None, keys


async def test_finder_delete_and_drag_are_sensitive(tmp_path: Path) -> None:
    items = [node("AXImage", "", (10, 10, 40, 40), description="report.pdf", pid=FINDER.pid, actions=("AXPress",))]
    host = FakeHost(app=FINDER, nodes=items, hit=items[0], focused=items[0])
    ctx = await _observed(tmp_path, host)
    assert S in perms(DesktopPressKeys(), ctx, keys="backspace")
    assert S in perms(DesktopDrag(), ctx, from_ref="e1", to_x=300, to_y=300)


# ----------------------------------------------------------------------------- opening apps


def test_open_app_rules() -> None:
    allow = ["TextEdit", "Terminal"]
    assert open_app_reasons("TextEdit", allow) == []
    assert open_app_reasons("terminal", allow)  # protected even when allowlisted
    assert open_app_reasons("iTerm2", allow)
    assert open_app_reasons("Safari", allow)  # not allowlisted


async def test_open_app_tool_permissions(tmp_path: Path) -> None:
    ctx = await _observed(tmp_path, FakeHost())
    assert perms(DesktopOpenApp(), ctx, name="TextEdit") == {Permission.EXECUTE}  # default allowlist
    assert S in perms(DesktopOpenApp(), ctx, name="Terminal")
    assert S in perms(DesktopOpenApp(), ctx, name="Mail")


# ----------------------------------------------------------------------------- sandbox relaxation


async def test_sandboxed_relaxes_host_rules_but_keeps_outward_ones(tmp_path: Path) -> None:
    host = FakeHost(app=TERMINAL, nodes=[*BENIGN, node("AXButton", "Send", (100, 10, 40, 20))], hit=None, focused=None)
    ctx = await _observed(tmp_path, host, sandboxed=True)
    assert perms(DesktopClick(), ctx, ref="e1") == {Permission.EXECUTE}
    assert perms(DesktopClick(), ctx, x=900, y=900) == {Permission.EXECUTE}
    assert S in perms(DesktopClick(), ctx, ref="e3")
    assert S in perms(DesktopPressKeys(), ctx, keys="Return")
    assert S in perms(DesktopOpenApp(), ctx, name="Terminal")


# ----------------------------------------------------------------------------- time of check / time of use


async def test_app_switch_after_decision_refuses_to_act(tmp_path: Path) -> None:
    host = FakeHost(nodes=BENIGN, focused=BENIGN[1])
    ctx = await _observed(tmp_path, host)
    tool = DesktopType()
    args = tool.Input(text="echo hi")
    assert tool.permissions_for(args, ctx) == {Permission.EXECUTE}
    host.app = TERMINAL  # a terminal comes to the front between the decision and the action
    with pytest.raises(PermissionDenied, match="changed"):
        await tool.run(args, ctx)
    assert [e for e in host.events if e[0] in ("text", "key", "mouse")] == []


async def test_unassessed_sensitive_run_is_refused(tmp_path: Path) -> None:
    host = FakeHost(nodes=BENIGN, focused=BENIGN[1])
    ctx = await _observed(tmp_path, host)
    with pytest.raises(PermissionDenied):
        await DesktopPressKeys().run(DesktopPressKeys.Input(keys="cmd+q"), ctx)
    assert host.events == []


async def test_assessed_benign_click_runs_and_verifies(tmp_path: Path) -> None:
    host = FakeHost(nodes=BENIGN, hit=BENIGN[0], focused=BENIGN[1])
    ctx = await _observed(tmp_path, host)
    tool = DesktopClick()
    args = tool.Input(ref="e1")
    tool.permissions_for(args, ctx)
    out = await tool.run(args, ctx)
    assert ("mouse", "down", 30, 20, "left", 1) in host.events
    v = await tool.verify(args, out, ctx)
    assert v.status == "failed"  # fake UI did not change: never a fake success


def test_tools_are_desktop_environment_and_baseline_execute() -> None:
    for t in build_desktop_tools():
        assert t.spec.environment == "desktop"
        if t.spec.name not in ("desktop_observe", "desktop_screenshot"):
            assert t.spec.permissions == {Permission.EXECUTE}
        else:
            assert t.spec.permissions == {Permission.READ}
