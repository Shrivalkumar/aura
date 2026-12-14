from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path
from typing import Any

import pytest

from app.config.settings import Settings
from app.security.permissions import Permission
from app.tools.base import ToolContext
from app.tools.terminal import build_terminal_tools, run_command

TOOLS = {t.spec.name: t for t in build_terminal_tools()}
HAS_PY3 = shutil.which("python3") is not None


async def run_term(ctx: ToolContext, **kwargs: Any) -> Any:
    tool = TOOLS["terminal_run"]
    args = tool.Input.model_validate(kwargs)
    return args, await tool.run(args, ctx)


def test_specs() -> None:
    assert set(TOOLS) == {"terminal_run", "process_list", "env_check"}
    assert TOOLS["terminal_run"].spec.permissions == {Permission.EXECUTE}
    assert TOOLS["process_list"].spec.permissions == {Permission.READ}
    assert TOOLS["env_check"].spec.permissions == {Permission.READ}
    for t in TOOLS.values():
        assert t.spec.category == "terminal"
        t.describe()


async def test_terminal_run_happy_path(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "sub").mkdir()
    (workspace / "sub/file.txt").write_text("hello world\n")
    args, out = await run_term(tool_ctx, command="cat file.txt", cwd="sub")
    assert out.exit_code == 0 and not out.timed_out
    assert "hello world" in out.stdout and out.stdout.startswith("<untrusted_content")
    assert out.cwd == "sub"
    v = await TOOLS["terminal_run"].verify(args, out, tool_ctx)
    assert v.status == "passed"

    args, out = await run_term(tool_ctx, command=["ls", "-1", "sub"])
    assert "file.txt" in out.stdout


async def test_nonzero_exit_is_result_not_exception(tool_ctx: ToolContext) -> None:
    args, out = await run_term(tool_ctx, command="ls does-not-exist")
    assert out.exit_code not in (0, None)
    v = await TOOLS["terminal_run"].verify(args, out, tool_ctx)
    assert v.status == "failed"
    assert "does-not-exist" in v.evidence["stderr_tail"]


async def test_output_truncation(tool_ctx: ToolContext, settings: Settings, workspace: Path) -> None:
    settings.max_output_bytes = 1000
    (workspace / "big.txt").write_text("y" * 50_000)
    _, out = await run_term(tool_ctx, command="cat big.txt")
    assert out.exit_code == 0
    assert out.stdout_truncated is True
    assert out.stdout.count("y") <= 1000


async def test_env_is_scrubbed(tool_ctx: ToolContext, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AURA_TEST_SECRET_TOKEN", "s3cr3t-value-123")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    _, out = await run_term(tool_ctx, command="env")
    assert out.exit_code == 0
    assert "s3cr3t-value-123" not in out.stdout
    assert "sk-should-not-leak" not in out.stdout
    assert "AURA_SANDBOXED=1" in out.stdout


@pytest.mark.skipif(not HAS_PY3, reason="python3 not on PATH")
async def test_timeout_kills_process_group(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "sleeper.py").write_text(
        "import subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open('child.pid', 'w').write(str(p.pid))\n"
        "time.sleep(60)\n"
    )
    start = time.monotonic()
    args, out = await run_term(tool_ctx, command="python3 sleeper.py", timeout_s=2)
    assert time.monotonic() - start < 15
    assert out.timed_out is True and out.exit_code is None
    v = await TOOLS["terminal_run"].verify(args, out, tool_ctx)
    assert v.status == "failed"
    pid_file = workspace / "child.pid"
    assert pid_file.exists(), "child did not start in time"
    child = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    alive = True
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            alive = False
            break
        await asyncio.sleep(0.1)
    assert not alive, "grandchild process survived the timeout"


async def test_timeout_capped_by_settings(tool_ctx: ToolContext, settings: Settings) -> None:
    from app.tools.terminal.runner import effective_timeout

    settings.command_timeout_s = 5
    assert effective_timeout(tool_ctx, 1000) == 5
    assert effective_timeout(tool_ctx, None) == 5
    assert effective_timeout(tool_ctx, 2) == 2


def test_arbitrary_code_escalation(tool_ctx: ToolContext, settings: Settings) -> None:
    tool = TOOLS["terminal_run"]
    py = tool.Input.model_validate({"command": "python3 script.py"})
    ls = tool.Input.model_validate({"command": "ls"})
    npm = tool.Input.model_validate({"command": "npm test"})
    settings.sandboxed = False
    assert Permission.SENSITIVE in tool.permissions_for(py, tool_ctx)
    assert tool.permissions_for(ls, tool_ctx) == {Permission.EXECUTE}
    assert tool.permissions_for(npm, tool_ctx) >= {Permission.SENSITIVE, Permission.EXTERNAL}
    settings.sandboxed = True
    assert tool.permissions_for(py, tool_ctx) == {Permission.EXECUTE}
    assert tool.permissions_for(npm, tool_ctx) == {Permission.EXECUTE, Permission.EXTERNAL}


async def test_run_command_helper(tool_ctx: ToolContext) -> None:
    res = await run_command(["echo", "hi there"], tool_ctx, cwd=".", timeout=10)
    assert res.ok and res.stdout.strip() == "hi there"


async def test_stdin_and_literal_argv(tool_ctx: ToolContext) -> None:
    # argv lists are passed literally: no shell expansion happens.
    res = await run_command(["echo", "$(whoami)", "`id`", "a;b"], tool_ctx)
    assert res.stdout.strip() == "$(whoami) `id` a;b"


async def test_process_list(tool_ctx: ToolContext) -> None:
    tool = TOOLS["process_list"]
    out = await tool.run(tool.Input.model_validate({"limit": 5}), tool_ctx)
    assert out.total >= 1 and len(out.processes) <= 5
    assert all(p.pid > 0 for p in out.processes)


async def test_env_check_never_reveals_values(tool_ctx: ToolContext, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AURA_TEST_SECRET_TOKEN", "s3cr3t-value-123")
    tool = TOOLS["env_check"]
    out = await tool.run(tool.Input.model_validate({}), tool_ctx)
    names = {t.name for t in out.tools}
    assert names == {"python3", "node", "npm", "git", "cmake", "g++", "docker"}
    git = next(t for t in out.tools if t.name == "git")
    if shutil.which("git"):
        assert git.available and git.version and "git" in git.version.lower()
    dumped = out.model_dump_json()
    assert "s3cr3t-value-123" not in dumped
    assert "AURA_TEST_SECRET_TOKEN" not in out.subprocess_env_vars
