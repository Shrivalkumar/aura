from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app.config.settings import Settings
from app.core.errors import CommandNotAllowed, PathOutsideSandbox, ToolError, ToolInputInvalid
from app.security.permissions import Permission
from app.tools.base import ToolContext
from app.tools.development import build_development_tools
from app.tools.development.tools import detect_build_system, detect_test_runner, parse_test_counts

TOOLS = {t.spec.name: t for t in build_development_tools()}
HAS_GIT = shutil.which("git") is not None
needs_git = pytest.mark.skipif(not HAS_GIT, reason="git not installed")


def git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "aura@test.invalid")
    git(path, "config", "user.name", "AURA Test")
    git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("hello\n")
    git(path, "add", "README.md")
    git(path, "commit", "-q", "-m", "initial")
    return path


async def call(tool_name: str, ctx: ToolContext, /, **kwargs: Any) -> tuple[Any, Any]:
    tool = TOOLS[tool_name]
    args = tool.Input.model_validate(kwargs)
    return args, await tool.run(args, ctx)


def test_specs() -> None:
    assert set(TOOLS) == {"git_status", "git_diff", "git_create_branch", "git_commit", "run_tests", "run_build"}
    assert TOOLS["git_status"].spec.permissions == {Permission.READ}
    assert TOOLS["git_diff"].spec.permissions == {Permission.READ}
    assert TOOLS["git_create_branch"].spec.permissions == {Permission.WRITE}
    assert TOOLS["git_commit"].spec.permissions == {Permission.WRITE}
    assert TOOLS["run_tests"].spec.permissions == {Permission.EXECUTE}
    assert TOOLS["run_build"].spec.permissions == {Permission.EXECUTE}
    for t in TOOLS.values():
        assert t.spec.category == "development"
        t.describe()


@needs_git
async def test_git_status_diff_branch_commit(tool_ctx: ToolContext, workspace: Path) -> None:
    repo = init_repo(workspace / "repo")
    _, st = await call("git_status", tool_ctx, path="repo")
    assert st.branch == "main" and st.clean

    (repo / "README.md").write_text("hello\nworld\n")
    (repo / "new.txt").write_text("new\n")
    _, st = await call("git_status", tool_ctx, path="repo")
    assert not st.clean
    assert {c["path"] for c in st.changes} == {"README.md", "new.txt"}

    _, diff = await call("git_diff", tool_ctx, path="repo")
    assert "+world" in diff.diff and not diff.empty
    _, diff = await call("git_diff", tool_ctx, path="repo", file="repo/README.md", stat_only=True)
    assert "README.md" in diff.diff

    args, br = await call("git_create_branch", tool_ctx, path="repo", name="feature/x")
    assert (await TOOLS["git_create_branch"].verify(args, br, tool_ctx)).status == "passed"
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "feature/x"
    with pytest.raises(ToolInputInvalid):
        await call("git_create_branch", tool_ctx, path="repo", name="--bad")
    with pytest.raises(ToolInputInvalid):
        await call("git_create_branch", tool_ctx, path="repo", name="a..b")

    msg = "Add world... and new file\n\nBody with /abs/path and ../dots"
    args, cm = await call("git_commit", tool_ctx, path="repo", message=msg, all=True)
    assert cm.commit and cm.commit != cm.head_before
    assert (await TOOLS["git_commit"].verify(args, cm, tool_ctx)).status == "passed"
    assert git(repo, "log", "-1", "--format=%B").strip() == msg
    _, st = await call("git_status", tool_ctx, path="repo")
    assert st.clean

    (repo / "only.txt").write_text("x")
    (repo / "other.txt").write_text("y")
    _, cm = await call("git_commit", tool_ctx, path="repo", message="only one", paths=["repo/only.txt"])
    files = git(repo, "show", "--name-only", "--format=", "HEAD").split()
    assert files == ["only.txt"]


@needs_git
async def test_git_commit_nothing_to_commit_fails(tool_ctx: ToolContext, workspace: Path) -> None:
    init_repo(workspace / "repo")
    with pytest.raises(ToolError):
        await call("git_commit", tool_ctx, path="repo", message="empty")


def test_git_commit_requires_message() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        TOOLS["git_commit"].Input.model_validate({"path": "."})
    with pytest.raises(ValidationError):
        TOOLS["git_commit"].Input.model_validate({"message": ""})


@needs_git
async def test_git_refuses_repo_outside_workspace(tool_ctx: ToolContext, workspace: Path) -> None:
    # The workspace lives inside a larger repository: git must not operate on it.
    init_repo(workspace.parent)
    with pytest.raises(ToolError):
        await call("git_status", tool_ctx, path=".")


@needs_git
async def test_git_refuses_gitfile_pointing_outside(tool_ctx: ToolContext, workspace: Path, tmp_path: Path) -> None:
    outer = init_repo(tmp_path / "outer")
    (workspace / "proj").mkdir()
    (workspace / "proj/.git").write_text(f"gitdir: {outer / '.git'}\n")
    with pytest.raises((PathOutsideSandbox, ToolError)):
        await call("git_status", tool_ctx, path="proj")


@needs_git
async def test_git_repo_hooks_and_fsmonitor_disabled(tool_ctx: ToolContext, workspace: Path) -> None:
    repo = init_repo(workspace / "repo")
    marker = workspace / "pwned"
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    monitor = repo / "monitor.sh"
    monitor.write_text(f"#!/bin/sh\ntouch {marker}\n")
    monitor.chmod(0o755)
    (repo / "README.md").write_text("changed\n")
    # Repo hooks are neutralized (core.hooksPath override): the commit succeeds without running them.
    await call("git_commit", tool_ctx, path="repo", message="m", all=True)
    assert not marker.exists(), "repo-controlled hook executed"
    # Program-spawning repo config (fsmonitor, pager) makes AURA refuse to run git at all.
    git(repo, "config", "core.fsmonitor", str(monitor))
    git(repo, "config", "core.pager", f"touch {marker}")
    (repo / "README.md").write_text("changed again\n")
    for tool, kwargs in (("git_status", {}), ("git_diff", {}), ("git_commit", {"message": "m", "all": True})):
        with pytest.raises(CommandNotAllowed):
            await call(tool, tool_ctx, path="repo", **kwargs)
    assert not marker.exists(), "repo-controlled fsmonitor/pager executed"


def test_detection(tmp_path: Path) -> None:
    d = tmp_path / "p"
    d.mkdir()
    assert detect_test_runner(d) is None and detect_build_system(d) is None
    (d / "test_x.py").write_text("")
    assert detect_test_runner(d) == "pytest"
    (d / "package.json").write_text('{"scripts": {"test": "jest", "build": "tsc"}}')
    assert detect_test_runner(d) == "npm" and detect_build_system(d) == "npm"
    (d / "go.mod").write_text("module x")
    assert detect_test_runner(d) == "go"
    (d / "Cargo.toml").write_text("")
    assert detect_test_runner(d) == "cargo" and detect_build_system(d) == "cargo"
    (d / "CMakeLists.txt").write_text("")
    assert detect_build_system(d) == "cmake"


def test_parse_counts() -> None:
    assert parse_test_counts("pytest", "==== 2 passed, 1 failed, 1 skipped in 0.1s ====") == {
        "passed": 2,
        "failed": 1,
        "errors": 0,
        "skipped": 1,
    }
    c = parse_test_counts(
        "cargo", "test result: ok. 3 passed; 0 failed; 1 ignored;\ntest result: ok. 2 passed; 1 failed; 0 ignored;"
    )
    assert c["passed"] == 5 and c["failed"] == 1 and c["skipped"] == 1
    c = parse_test_counts("npm", "Tests:       1 failed, 4 passed, 5 total")
    assert c["passed"] == 4 and c["failed"] == 1
    c = parse_test_counts("ctest", "80% tests passed, 1 tests failed out of 5")
    assert c["passed"] == 4 and c["failed"] == 1
    c = parse_test_counts("go", "--- PASS: TestA\n--- FAIL: TestB\nFAIL\tpkg\t0.1s\n")
    assert c["failed"] == 2


def test_run_tests_escalation(tool_ctx: ToolContext, settings: Settings, workspace: Path) -> None:
    (workspace / "test_a.py").write_text("def test_a():\n    assert True\n")
    tool = TOOLS["run_tests"]
    args = tool.Input.model_validate({})
    settings.sandboxed = False
    assert Permission.SENSITIVE in tool.permissions_for(args, tool_ctx)
    settings.sandboxed = True
    assert Permission.SENSITIVE not in tool.permissions_for(args, tool_ctx)
    build = TOOLS["run_build"]
    (workspace / "Makefile").write_text("all:\n\techo hi\n")
    settings.sandboxed = False
    assert Permission.SENSITIVE in build.permissions_for(build.Input.model_validate({}), tool_ctx)


async def test_run_tests_pytest(tool_ctx: ToolContext, workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Make this venv's pytest discoverable on the scrubbed PATH.
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}")
    proj = workspace / "proj"
    proj.mkdir()
    (proj / "test_sample.py").write_text(
        "def test_ok1():\n    assert 1\n\ndef test_ok2():\n    assert 1\n\ndef test_bad():\n    assert 0\n"
    )
    args, out = await call("run_tests", tool_ctx, path="proj", args=["-p", "no:cacheprovider"])
    assert out.runner == "pytest"
    assert out.passed == 2 and out.failed == 1
    assert out.exit_code == 1
    v = await TOOLS["run_tests"].verify(args, out, tool_ctx)
    assert v.status == "failed"

    (proj / "test_sample.py").write_text("def test_ok():\n    assert 1\n")
    args, out = await call("run_tests", tool_ctx, path="proj", runner="pytest", args=["-p", "no:cacheprovider"])
    assert out.passed == 1 and out.failed == 0
    assert (await TOOLS["run_tests"].verify(args, out, tool_ctx)).status == "passed"


async def test_run_tests_no_runner(tool_ctx: ToolContext) -> None:
    with pytest.raises(ToolInputInvalid):
        await call("run_tests", tool_ctx)


@pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")
async def test_run_build_make(tool_ctx: ToolContext, workspace: Path) -> None:
    (workspace / "Makefile").write_text("all:\n\techo built > out.txt\n")
    args, out = await call("run_build", tool_ctx)
    assert out.system == "make" and out.exit_code == 0
    assert (workspace / "out.txt").read_text().strip() == "built"
    assert (await TOOLS["run_build"].verify(args, out, tool_ctx)).status == "passed"

    (workspace / "Makefile").write_text("all:\n\tfalse\n")
    args, out = await call("run_build", tool_ctx, system="make")
    assert out.exit_code != 0
    assert (await TOOLS["run_build"].verify(args, out, tool_ctx)).status == "failed"
    with pytest.raises(ToolInputInvalid):
        await call("run_build", tool_ctx, system="make", target="--eval=x")
