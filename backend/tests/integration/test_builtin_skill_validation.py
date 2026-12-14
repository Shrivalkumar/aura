"""Builtin skills are installed unvalidated and earn ``validated`` only by really running.

Each builtin's sample inputs (plus its ``setup_files`` fixtures) run through the real
container: real tools, the ActionExecutor, policy and approvals, in a temp workspace.
EXECUTE steps need human approval outside the sandbox; the test plays the human.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from app.config.settings import Settings
from app.services.container import Container, build_container
from app.skills.builtin import load_builtin_skills
from app.skills.store import SkillStore
from tests.fakes import ScriptedLLM

BUILTINS = sorted(s.name for s in load_builtin_skills())

# Skills that need host tooling beyond Python; skipped (not weakened) when it is missing.
REQUIRES: dict[str, list[str]] = {
    "create_python_venv": ["python3"],
    "setup_cpp_project": ["cmake", "c++"],
}


@pytest.fixture
async def container(settings: Settings) -> AsyncIterator[Container]:
    settings.approval_timeout_s = 60
    c = build_container(settings, llm_override=ScriptedLLM())
    await c.db.create_all()
    await c.startup()
    yield c
    await c.shutdown()


@contextlib.asynccontextmanager
async def human_approves(c: Container) -> AsyncIterator[list[Any]]:
    """Approve every pending approval (validation runs without a task id)."""
    decided: list[Any] = []

    async def _loop() -> None:
        while True:
            for a in await c.approvals.list(status="pending"):
                decided.append(await c.approvals.decide(a.id, True, "test"))
            await asyncio.sleep(0.05)

    task = asyncio.create_task(_loop())
    try:
        yield decided
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def test_builtins_install_unvalidated(container: Container) -> None:
    assert container.skills is not None
    records = await container.skills.store.list(latest_only=True)
    builtins = {r.name: r for r in records if r.source == "builtin"}
    assert set(builtins) == set(BUILTINS)
    for r in builtins.values():
        assert r.status == "proposed", r.name
        assert r.last_validated_at is None
        assert r.validation_report and r.validation_report["validated"] is False
    assert await container.skills.planning_hint("write a markdown report") == ""  # unvalidated: never hinted


@pytest.mark.parametrize("name", BUILTINS)
async def test_builtin_sample_inputs_pass_real_validation(container: Container, workspace: Path, name: str) -> None:
    missing = [b for b in REQUIRES.get(name, []) if shutil.which(b) is None]
    if missing:
        pytest.skip(f"{name} cannot validate offline here: missing {missing}")
    assert container.skills is not None
    rec = await container.skills.store.get_latest(name)
    assert rec is not None and rec.status == "proposed"
    async with human_approves(container):
        validated = await asyncio.wait_for(container.skills.validate(rec.id), 300)
    report = validated.validation_report or {}
    assert validated.status == "validated", report.get("error")
    assert report["success"] is True and report["checks_run"] is True
    assert report["checks"] and all(ch["passed"] for ch in report["checks"])
    assert validated.last_validated_at is not None
    scratch = workspace / report["scratch_dir"]
    assert scratch.is_dir()  # really ran inside the workspace
    if name == "organize_folder_by_extension":
        assert sorted(p.name for p in (scratch / "organize_demo" / "txt").iterdir()) == ["a.txt", "b.txt"]
        assert (scratch / "organize_demo" / "keep.md").is_file()
    if name == "create_python_venv":
        assert (scratch / "venv_demo" / ".venv" / "pyvenv.cfg").is_file()


async def test_validate_builtins_service_and_trust_revocation(container: Container) -> None:
    assert container.skills is not None
    async with human_approves(container):
        results = await asyncio.wait_for(container.skills.validate_builtins(), 600)
    assert set(results) == set(BUILTINS)
    report_rec = results["generate_markdown_report"]
    assert report_rec.status == "validated"
    # Second call skips already validated skills.
    async with human_approves(container):
        again = await container.skills.validate_builtins()
    assert all(r.status != "validated" for r in again.values())
    # A failing re-validation of a builtin revokes trust (builtins are no longer exempt).
    failed = await container.skills.validate(report_rec.id, {"path": "x.txt", "title": "T"})  # not .md
    assert failed.status == "proposed"


async def test_reinstall_keeps_real_validation_and_demotes_parse_only(container: Container) -> None:
    assert container.skills is not None
    store: SkillStore = container.skills.store
    rec = await store.get_latest("generate_markdown_report")
    assert rec is not None
    validated = await container.skills.validate(rec.id)
    assert validated.status == "validated"
    await container.skills.load_builtins()  # restart: unchanged definition keeps the earned status
    assert (await store.get(rec.id)).status == "validated"

    # Legacy rows marked validated by the old parse-only install are demoted.
    legacy = await store.get_latest("create_python_venv")
    assert legacy is not None
    await store.record_result(
        legacy.id,
        True,
        report={"builtin": True, "detail": "definition parsed and checked at install time"},
        validation=True,
    )
    assert (await store.get(legacy.id)).status == "validated"
    await container.skills.load_builtins()
    assert (await store.get(legacy.id)).status == "proposed"
