"""Layer-neutral errors: BillingRequired lives in core; computer code never depends on LLM errors."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.core import errors
from app.core.errors import (
    AuraError,
    BillingRequired,
    CapabilityUnsupported,
    ComputerCapabilityUnsupported,
    ComputerError,
    LLMCapabilityUnsupported,
    LLMError,
)

APP = Path(__file__).resolve().parents[2] / "app"


def test_billing_required_in_core_with_reexport() -> None:
    from app.llm.providers import BillingRequired as from_providers
    from app.llm.providers.openai_compat import BillingRequired as from_compat

    assert from_providers is BillingRequired is from_compat
    assert issubclass(BillingRequired, LLMError)
    e = BillingRequired("402")
    assert (e.code, e.http_status, e.retryable) == ("billing_required", 402, False)


def test_capability_unsupported_hierarchy() -> None:
    assert issubclass(CapabilityUnsupported, AuraError) and not issubclass(CapabilityUnsupported, LLMError)
    assert issubclass(LLMCapabilityUnsupported, LLMError) and issubclass(
        LLMCapabilityUnsupported, CapabilityUnsupported
    )
    assert issubclass(ComputerCapabilityUnsupported, ComputerError)
    assert issubclass(ComputerCapabilityUnsupported, CapabilityUnsupported)
    assert not issubclass(ComputerCapabilityUnsupported, LLMError)  # never reaches the router's LLM fallback
    assert LLMCapabilityUnsupported("x").http_status == 501
    assert ComputerCapabilityUnsupported("x").http_status == 501
    assert ComputerCapabilityUnsupported("x").code == "computer_capability_unsupported"
    assert LLMCapabilityUnsupported("x").code == "llm_capability_unsupported"


async def test_computer_session_raises_computer_error() -> None:
    from app.computer.desktop.session import DesktopSession

    desk = DesktopSession()
    with pytest.raises(ComputerCapabilityUnsupported):
        await desk.drag(from_xy=(0, 0), to_xy=(1, 1))


def _imports(pkg: Path) -> set[str]:
    out: set[str] = set()
    for f in pkg.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module:
                out.add(node.module)
                out.update(f"{node.module}.{a.name}" for a in node.names)
            elif isinstance(node, ast.Import):
                out.update(a.name for a in node.names)
    return out


def test_computer_does_not_import_llm_agent_or_api() -> None:
    bad = {m for m in _imports(APP / "computer") if m.startswith(("app.llm", "app.agent", "app.api", "app.services"))}
    assert bad == set()


def test_computer_never_uses_llm_capability_error() -> None:
    names = _imports(APP / "computer")
    assert "app.core.errors.LLMCapabilityUnsupported" not in names
    assert "app.core.errors.LLMError" not in names
    assert hasattr(errors, "CapabilityUnsupported")
