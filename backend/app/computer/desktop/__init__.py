"""Desktop adapter (mss screenshots; xdotool input on Linux X11)."""

from app.computer.desktop.session import DesktopSession, detect_capabilities, to_xdotool_keys

__all__ = ["DesktopSession", "detect_capabilities", "to_xdotool_keys"]
