from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.config.settings import Settings
from app.database.session import Database
from app.security.sandbox import PathGuard
from app.tools.base import ToolContext


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    return ws


@pytest.fixture
def settings(tmp_path: Path, workspace: Path) -> Settings:
    return Settings(
        env="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        data_dir=tmp_path / "data",
        workspace_dirs=[workspace],
        browser_headless=True,
        _env_file=None,  # type: ignore[call-arg]
    )


@pytest.fixture
def path_guard(workspace: Path) -> PathGuard:
    return PathGuard([workspace])


@pytest.fixture
def tool_ctx(path_guard: PathGuard, settings: Settings) -> ToolContext:
    return ToolContext(task_id="test-task", path_guard=path_guard, settings=settings)


@pytest.fixture
async def db(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings.database_url)
    await database.create_all()
    yield database
    await database.dispose()
