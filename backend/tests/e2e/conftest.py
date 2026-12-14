"""E2E fixtures: real container (tools, browser, security, memory, DB) with a scripted model."""

from __future__ import annotations

import asyncio
import functools
import http.server
import re
import threading
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from app.config.settings import Settings
from app.llm.base import Message
from app.services.container import Container, build_container
from tests.fakes import ScriptedLLM

SITE = Path(__file__).parent / "site"


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a: Any) -> None:
        pass


@pytest.fixture(scope="session")
def site_url() -> Iterator[str]:
    handler = functools.partial(_Quiet, directory=str(SITE))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def e2e_settings(tmp_path: Path) -> Settings:
    ws = tmp_path / "workspace"
    ws.mkdir()
    return Settings(
        env="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'aura.db'}",
        data_dir=tmp_path / "data",
        workspace_dirs=[ws],
        browser_headless=True,
        approval_timeout_s=20,
        _env_file=None,  # type: ignore[call-arg]
    )


async def start_container(settings: Settings, llm: ScriptedLLM) -> Container:
    c = build_container(settings, llm_override=llm)
    await c.db.create_all()
    await c.startup()
    return c


@pytest.fixture
async def make_container(e2e_settings: Settings) -> AsyncIterator[Any]:
    started: list[Container] = []

    async def _make(llm: ScriptedLLM) -> Container:
        c = await start_container(e2e_settings, llm)
        started.append(c)
        return c

    yield _make
    for c in started:
        await c.shutdown()


async def wait_terminal(c: Container, task_id: str, timeout: float = 60) -> Any:
    async def _w() -> Any:
        while True:
            t = await c.repo.get(task_id)
            if t.status in ("completed", "failed", "cancelled"):
                return t
            await asyncio.sleep(0.05)

    return await asyncio.wait_for(_w(), timeout)


async def approve_all_pending(
    c: Container, task_id: str, approve: bool, timeout: float = 30, count: int = 1
) -> list[Any]:
    decided: list[Any] = []

    async def _w() -> None:
        while len(decided) < count:
            for a in await c.approvals.list(status="pending"):
                if a.task_id == task_id:
                    decided.append(await c.approvals.decide(a.id, approve, "e2e"))
            await asyncio.sleep(0.05)

    await asyncio.wait_for(_w(), timeout)
    return decided


def last_user(msgs: list[Message]) -> str:
    for m in reversed(msgs):
        if m.role == "user" and isinstance(m.content, str):
            return m.content
    return ""


def ref_for(msgs: list[Message], role: str, name: str) -> str:
    """Find an element ref in the latest observation, like a model reading the page would."""
    text = last_user(msgs)
    m = re.search(rf"\[(e\d+)\] {role} '{re.escape(name)}'", text)
    if not m:
        raise AssertionError(f"element {role} {name!r} not in observation:\n{text[:3000]}")
    return m.group(1)
