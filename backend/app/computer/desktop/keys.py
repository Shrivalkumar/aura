"""Key-chord parsing shared by the desktop backends and the desktop tools' safety rules.

A chord is ``modifier+...+key`` (e.g. ``Cmd+Shift+T``, ``Enter``, ``ctrl+a``). Names are
case-insensitive and normalized to a canonical vocabulary:

* modifiers: ``cmd``, ``ctrl``, ``option``, ``shift`` (``meta``/``super``/``command`` -> cmd,
  ``alt``/``opt`` -> option, ``control`` -> ctrl)
* keys: single characters (``a``, ``1``, ``/``) or names (``return``, ``escape``, ``tab``,
  ``space``, ``backspace``, ``forwarddelete``, ``up``, ``f5``, ``power``...). On macOS the key
  labelled "delete" is backspace, so ``delete`` maps to ``backspace``; use ``forwarddelete``
  for the forward-delete key.

Only exactly one non-modifier key per chord is accepted, so a chord can never smuggle a
sequence of keystrokes.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import ValidationFailure

MODIFIER_ALIASES: dict[str, str] = {
    "cmd": "cmd",
    "command": "cmd",
    "meta": "cmd",
    "super": "cmd",
    "win": "cmd",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "option",
    "opt": "option",
    "option": "option",
    "shift": "shift",
}

KEY_ALIASES: dict[str, str] = {
    "enter": "return",
    "return": "return",
    "kpenter": "kpenter",
    "numpadenter": "kpenter",
    "esc": "escape",
    "escape": "escape",
    "tab": "tab",
    "space": "space",
    "spacebar": "space",
    "backspace": "backspace",
    "delete": "backspace",
    "del": "forwarddelete",
    "forwarddelete": "forwarddelete",
    "up": "up",
    "arrowup": "up",
    "down": "down",
    "arrowdown": "down",
    "left": "left",
    "arrowleft": "left",
    "right": "right",
    "arrowright": "right",
    "pageup": "pageup",
    "pagedown": "pagedown",
    "home": "home",
    "end": "end",
    "help": "help",
    "power": "power",
    "eject": "eject",
    "capslock": "capslock",
    "plus": "=",
    "minus": "-",
    "equal": "=",
    "comma": ",",
    "period": ".",
    "slash": "/",
    "backslash": "\\",
    "semicolon": ";",
    "quote": "'",
    "backquote": "`",
    "bracketleft": "[",
    "bracketright": "]",
}
KEY_ALIASES.update({f"f{i}": f"f{i}" for i in range(1, 21)})

PRINTABLE_KEYS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-=[]\\;',./`")

# macOS virtual key codes (ANSI layout, Carbon kVK_* constants).
MAC_KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36, "l": 37,
    "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
    ".": 47, "tab": 48, "space": 49, "`": 50, "backspace": 51, "escape": 53,
    "capslock": 57, "kpenter": 76, "help": 114, "home": 115, "pageup": 116,
    "forwarddelete": 117, "end": 119, "pagedown": 121, "left": 123, "right": 124,
    "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
    "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
}  # fmt: skip
MAC_MODIFIER_KEYCODES: dict[str, int] = {"cmd": 55, "shift": 56, "option": 58, "ctrl": 59}
# CGEventFlags masks
MAC_MODIFIER_FLAGS: dict[str, int] = {"shift": 0x20000, "ctrl": 0x40000, "option": 0x80000, "cmd": 0x100000}


@dataclass(frozen=True)
class Chord:
    modifiers: frozenset[str]
    key: str

    def __str__(self) -> str:
        order = [m for m in ("ctrl", "option", "shift", "cmd") if m in self.modifiers]
        return "+".join([*order, self.key])


def parse_chord(keys: str) -> Chord:
    """Parse and normalize a key chord. Raises ``ValidationFailure`` for anything unknown."""
    parts = [p.strip() for p in (keys or "").split("+")]
    if not parts or any(not p for p in parts):
        raise ValidationFailure(f"invalid key chord: {keys!r}")
    mods: set[str] = set()
    key: str | None = None
    for raw in parts:
        low = raw.lower()
        if low in MODIFIER_ALIASES:
            mods.add(MODIFIER_ALIASES[low])
            continue
        if key is not None:
            raise ValidationFailure(f"a chord may contain only one non-modifier key: {keys!r}")
        if low in KEY_ALIASES:
            key = KEY_ALIASES[low]
        elif len(low) == 1 and low in PRINTABLE_KEYS:
            key = low
        else:
            raise ValidationFailure(f"unsupported key: {raw!r}")
    if key is None:
        raise ValidationFailure(f"key chord has no key, only modifiers: {keys!r}")
    return Chord(frozenset(mods), key)


__all__ = [
    "KEY_ALIASES",
    "MAC_KEYCODES",
    "MAC_MODIFIER_FLAGS",
    "MAC_MODIFIER_KEYCODES",
    "MODIFIER_ALIASES",
    "Chord",
    "parse_chord",
]
