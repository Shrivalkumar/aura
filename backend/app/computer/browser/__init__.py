"""Playwright browser adapter."""

from app.computer.browser.guard import NavigationGuard, normalize_url
from app.computer.browser.session import BrowserSession, ExtractResult, FieldState, NavigationResult

__all__ = ["BrowserSession", "ExtractResult", "FieldState", "NavigationGuard", "NavigationResult", "normalize_url"]
