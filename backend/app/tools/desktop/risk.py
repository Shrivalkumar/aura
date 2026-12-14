"""Escalation rules for desktop input on the user's real machine.

Every rule only *adds* SENSITIVE (always human approval). The baseline for input is EXECUTE.
Rules (see docs/security.md, "Host desktop control"):

Always (sandboxed or not):
* target element label looks outward-facing/destructive (buy, send, delete, sign in, allow,
  trash, quit...), or it is a generic confirm button inside a dialog;
* typing into a secure (password) field; text containing a newline; ``submit`` (Return);
* key chords that submit/quit/close/delete/force-quit/lock/log out or launch apps
  (Return/Enter, cmd+q, cmd+w, cmd+delete, cmd+option+esc, ctrl+cmd+q, cmd+space...);
* opening a protected app (terminals, System Settings, password managers...) or any app not
  on ``AURA_DESKTOP_APP_ALLOWLIST``.

Additionally on a non-sandboxed host (the real Mac):
* ANY input while the frontmost app is protected (terminal/shell-capable, scripting, system
  settings, keychain/password managers, Activity Monitor, Installer, Disk Utility, auth agents),
  or while it cannot be determined;
* any input while the AURA dashboard itself is the focused window (no self-approval);
* a click/drag at raw coordinates where no element can be identified (fail safe), a ref that
  is not in the last observation, or typing when the focused element cannot be identified;
* key chords with delete/backspace and any drag while Finder is frontmost.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.computer.base import UIElement
from app.computer.desktop.keys import Chord, parse_chord
from app.computer.desktop.macos import AppInfo
from app.core.errors import ValidationFailure
from app.perception.grounding import element_at
from app.tools.browser.sensitivity import desktop_element_reason


@dataclass(frozen=True)
class ProtectedApp:
    label: str
    category: str  # terminal | scripting | ide | security | system


_P = ProtectedApp
PROTECTED_BUNDLES: dict[str, ProtectedApp] = {
    "com.apple.Terminal": _P("Terminal", "terminal"),
    "com.googlecode.iterm2": _P("iTerm2", "terminal"),
    "dev.warp.Warp-Stable": _P("Warp", "terminal"),
    "dev.warp.Warp": _P("Warp", "terminal"),
    "com.mitchellh.ghostty": _P("Ghostty", "terminal"),
    "net.kovidgoyal.kitty": _P("kitty", "terminal"),
    "org.alacritty": _P("Alacritty", "terminal"),
    "io.alacritty": _P("Alacritty", "terminal"),
    "com.github.wez.wezterm": _P("WezTerm", "terminal"),
    "co.zeit.hyper": _P("Hyper", "terminal"),
    "org.tabby": _P("Tabby", "terminal"),
    "com.apple.ScriptEditor2": _P("Script Editor", "scripting"),
    "com.apple.Automator": _P("Automator", "scripting"),
    "com.apple.shortcuts": _P("Shortcuts", "scripting"),
    "com.microsoft.VSCode": _P("Visual Studio Code", "ide"),
    "com.todesktop.230313mzl4w4u92": _P("Cursor", "ide"),
    "com.exafunction.windsurf": _P("Windsurf", "ide"),
    "dev.zed.Zed": _P("Zed", "ide"),
    "com.apple.dt.Xcode": _P("Xcode", "ide"),
    "com.apple.systempreferences": _P("System Settings", "security"),
    "com.apple.Settings": _P("System Settings", "security"),
    "com.apple.keychainaccess": _P("Keychain Access", "security"),
    "com.apple.Passwords": _P("Passwords", "security"),
    "com.1password.1password": _P("1Password", "security"),
    "com.agilebits.onepassword7": _P("1Password", "security"),
    "com.bitwarden.desktop": _P("Bitwarden", "security"),
    "com.apple.SecurityAgent": _P("SecurityAgent", "security"),
    "com.apple.LocalAuthentication.UIAgent": _P("Touch ID / password prompt", "security"),
    "com.apple.ActivityMonitor": _P("Activity Monitor", "system"),
    "com.apple.installer": _P("Installer", "system"),
    "com.apple.DiskUtility": _P("Disk Utility", "system"),
    "com.apple.loginwindow": _P("loginwindow", "system"),
}
PROTECTED_BUNDLE_PREFIXES: dict[str, ProtectedApp] = {"com.jetbrains.": _P("JetBrains IDE", "ide")}
# Name fallback (no bundle id, e.g. Linux window names). Lowercased, matched as whole words.
PROTECTED_NAMES: dict[str, ProtectedApp] = {
    "terminal": _P("Terminal", "terminal"),
    "iterm": _P("iTerm2", "terminal"),
    "iterm2": _P("iTerm2", "terminal"),
    "warp": _P("Warp", "terminal"),
    "ghostty": _P("Ghostty", "terminal"),
    "kitty": _P("kitty", "terminal"),
    "alacritty": _P("Alacritty", "terminal"),
    "wezterm": _P("WezTerm", "terminal"),
    "hyper": _P("Hyper", "terminal"),
    "tabby": _P("Tabby", "terminal"),
    "xterm": _P("xterm", "terminal"),
    "konsole": _P("Konsole", "terminal"),
    "script editor": _P("Script Editor", "scripting"),
    "automator": _P("Automator", "scripting"),
    "shortcuts": _P("Shortcuts", "scripting"),
    "visual studio code": _P("Visual Studio Code", "ide"),
    "code": _P("Visual Studio Code", "ide"),
    "cursor": _P("Cursor", "ide"),
    "xcode": _P("Xcode", "ide"),
    "system settings": _P("System Settings", "security"),
    "system preferences": _P("System Settings", "security"),
    "keychain access": _P("Keychain Access", "security"),
    "passwords": _P("Passwords", "security"),
    "1password": _P("1Password", "security"),
    "bitwarden": _P("Bitwarden", "security"),
    "securityagent": _P("SecurityAgent", "security"),
    "activity monitor": _P("Activity Monitor", "system"),
    "installer": _P("Installer", "system"),
    "disk utility": _P("Disk Utility", "system"),
}
FINDER_BUNDLE = "com.apple.finder"
_DASHBOARD_RX = re.compile(r"\bAURA\b")


def protected_app(
    app: AppInfo | None = None, *, name: str | None = None, bundle_id: str | None = None
) -> ProtectedApp | None:
    bid = bundle_id if bundle_id is not None else (app.bundle_id if app else "")
    nm = (name if name is not None else (app.name if app else "")) or ""
    if bid:
        if bid in PROTECTED_BUNDLES:
            return PROTECTED_BUNDLES[bid]
        for prefix, p in PROTECTED_BUNDLE_PREFIXES.items():
            if bid.startswith(prefix):
                return p
    low = nm.strip().lower()
    if low in PROTECTED_NAMES:
        return PROTECTED_NAMES[low]
    # Window-name style ("Terminal — zsh — 80x24", "user@host: ~"): match a protected app name word.
    for key, p in PROTECTED_NAMES.items():
        if len(key) > 4 and re.search(rf"(?<![a-z]){re.escape(key)}(?![a-z])", low):
            return p
    return None


def is_finder(app: AppInfo | None) -> bool:
    return bool(app and (app.bundle_id == FINDER_BUNDLE or (not app.bundle_id and app.name.lower() == "finder")))


# ----------------------------------------------------------------------------- chords
_LAUNCH_KEYS = {"space"}
_DELETE_KEYS = {"backspace", "forwarddelete"}


def chord_reason(chord: Chord) -> str | None:
    """Why pressing this chord is SENSITIVE regardless of the app, or None."""
    m, k = chord.modifiers, chord.key
    if k in {"return", "kpenter"}:
        return f"{chord} presses Return/Enter, which can submit, send or run"
    if k in {"power", "eject"}:
        return f"{chord} is a system power key"
    if "cmd" in m:
        if k == "q":
            if "ctrl" in m:
                return f"{chord} locks the screen"
            if "shift" in m:
                return f"{chord} logs out"
            return f"{chord} quits the application"
        if k == "w":
            return f"{chord} closes windows/tabs"
        if k in _DELETE_KEYS:
            return f"{chord} deletes / moves to Trash"
        if k == "escape" and "option" in m:
            return f"{chord} opens Force Quit"
        if k in _LAUNCH_KEYS:
            return f"{chord} opens Spotlight (can launch any app)"
    if "ctrl" in m and k in _LAUNCH_KEYS:
        return f"{chord} switches input source / opens launchers"
    return None


# ----------------------------------------------------------------------------- assessment
def _el_desc(el: UIElement) -> str:
    return f'{el.role} "{el.name[:60]}"'


class DesktopRisk:
    """Computes escalation reasons for one desktop tool call. Empty list => baseline permissions."""

    def __init__(self, session: Any, settings: Any) -> None:
        self.session = session
        self.sandboxed = bool(getattr(settings, "sandboxed", getattr(session, "sandboxed", False)))
        self._app: AppInfo | None = None
        self._app_loaded = False

    @property
    def host(self) -> bool:
        """True when acting on a real, non-sandboxed machine."""
        return not self.sandboxed

    def app(self) -> AppInfo | None:
        if not self._app_loaded:
            self._app = self.session.frontmost() if self.session is not None else None
            self._app_loaded = True
        return self._app

    # --- building blocks
    def context_reasons(self) -> list[str]:
        """Rules about *where* input lands (non-sandboxed host only)."""
        if not self.host or self.session is None:
            return []
        app = self.app()
        if app is None:
            return ["frontmost application cannot be determined (fail safe)"]
        p = protected_app(app)
        if p is not None:
            what = "terminal/shell-capable" if p.category in {"terminal", "scripting", "ide"} else "security-critical"
            return [f"frontmost app {app.name or p.label} is {what} ({p.label}); input there needs approval"]
        title = self.session.front_window_title(app) if hasattr(self.session, "front_window_title") else ""
        if title and _DASHBOARD_RX.search(title):
            return ["the AURA dashboard is the focused window; the agent may not operate its own controls"]
        return []

    def element_reasons(self, el: UIElement | None, what: str) -> list[str]:
        if el is None:
            return [f"{what}: no element could be identified (fail safe)"] if self.host else []
        out: list[str] = []
        if reason := desktop_element_reason(el):
            out.append(f"{what} {_el_desc(el)}: {reason}")
        if self.host:
            p = protected_app(name=el.attributes.get("app", ""), bundle_id=el.attributes.get("bundle_id", ""))
            if p is not None and (el.attributes.get("app") or el.attributes.get("bundle_id")):
                out.append(f"{what} belongs to protected app {p.label}")
        return out

    def ref_element(self, ref: str) -> UIElement | None:
        return self.session.element_info(ref) if self.session is not None else None

    def point_elements(self, x: float, y: float) -> list[UIElement]:
        """Elements at a screenshot-space point: live AX hit-test plus the last observation."""
        found: list[UIElement] = []
        if self.session is None:
            return found
        live = self.session.hit_test(x, y)
        if live is not None:
            found.append(live)
        obs = getattr(self.session, "last_observation", None)
        if obs is not None and (el := element_at(obs, x, y)) is not None:
            found.append(el)
        return found

    def target_reasons(self, ref: str | None, x: float | None, y: float | None, what: str) -> list[str]:
        if ref:
            el = self.ref_element(ref)
            if el is None:
                return [f"{what}: ref {ref} is not in the last observation (fail safe)"]
            return self.element_reasons(el, what)
        if x is None or y is None:
            return []
        els = self.point_elements(x, y)
        if not els:
            return self.element_reasons(None, f"{what} at ({x:g}, {y:g})")
        out: list[str] = []
        for el in els:
            out += self.element_reasons(el, f"{what} at ({x:g}, {y:g})")
        return out

    # --- per tool
    def click(self, ref: str | None, x: float | None, y: float | None) -> list[str]:
        return self.context_reasons() + self.target_reasons(ref, x, y, "click target")

    def type(self, text: str, ref: str | None, submit: bool) -> list[str]:
        out = self.context_reasons()
        if submit:
            out.append("submit=true presses Return, which can submit, send or run")
        if "\n" in text or "\r" in text:
            out.append("text contains a newline, which acts as Return")
        if ref:
            out += self.target_reasons(ref, None, None, "typing target")
        else:
            focused = self.session.focused_element() if self.session is not None else None
            if focused is None:
                if self.host:
                    out.append("typing into the focused element, which cannot be identified (fail safe)")
            elif reason := desktop_element_reason(focused):
                out.append(f"focused element {_el_desc(focused)}: {reason}")
        return out

    def keys(self, keys: str) -> list[str]:
        chord = parse_chord(keys)
        out = self.context_reasons()
        if reason := chord_reason(chord):
            out.append(reason)
        if self.host and chord.key in _DELETE_KEYS and is_finder(self.app()):
            out.append(f"{chord} in Finder can delete files")
        return out

    def scroll(self, ref: str | None) -> list[str]:
        out = self.context_reasons()
        if ref and self.ref_element(ref) is None:
            out.append(f"scroll target ref {ref} is not in the last observation (fail safe)")
        return out

    def drag(
        self,
        from_ref: str | None,
        to_ref: str | None,
        from_xy: tuple[float, float] | None,
        to_xy: tuple[float, float] | None,
    ) -> list[str]:
        out = self.context_reasons()
        fx, fy = from_xy if from_xy else (None, None)
        tx, ty = to_xy if to_xy else (None, None)
        out += self.target_reasons(from_ref, fx, fy, "drag source")
        out += self.target_reasons(to_ref, tx, ty, "drag destination")
        if self.host and is_finder(self.app()):
            out.append("dragging in Finder moves or deletes files")
        return out


def open_app_reasons(name: str, allowlist: list[str] | None) -> list[str]:
    """Opening apps: protected apps always need approval; others unless allowlisted."""
    if not name.strip():
        raise ValidationFailure("application name is empty")
    p = protected_app(name=name)
    if p is not None:
        return [f"opening {p.label} ({p.category}) always requires approval"]
    allowed = {a.strip().lower() for a in (allowlist or []) if not protected_app(name=a)}
    if name.strip().lower() not in allowed:
        return [f"{name!r} is not on AURA_DESKTOP_APP_ALLOWLIST"]
    return []


__all__ = [
    "PROTECTED_BUNDLES",
    "PROTECTED_NAMES",
    "DesktopRisk",
    "ProtectedApp",
    "chord_reason",
    "is_finder",
    "open_app_reasons",
    "protected_app",
]
