"""Independent security review: clustered short-option path-check bypass in the
command path validator (app/tools/terminal/runner.py:_path_candidates).

A clustered short option like `-mo<FILE>` / `-uo<FILE>` carries the output-file
value after an intermediate option letter, so `_path_candidates` extracts
`arg[2:]` = "o<FILE>" instead of "<FILE>". The real path the binary opens is
never checked, defeating both the workspace-escape check and the .git guard.
"""

from __future__ import annotations

import pytest

from app.tools.terminal import run_command
from app.tools.terminal.tools import TerminalRun, TerminalRunInput


async def test_sort_cluster_escapes_workspace(tool_ctx, workspace, tmp_path) -> None:
    (workspace / "in.txt").write_text("PAYLOAD\n")
    target = tmp_path / "outside_written.txt"  # OUTSIDE every workspace root
    from app.core.errors import PathOutsideSandbox

    with pytest.raises(PathOutsideSandbox):
        await run_command(["sort", f"-uo{target}", "in.txt"], tool_ctx)
    assert not target.exists(), f"wrote outside the workspace: {target.read_text() if target.exists() else ''!r}"


async def test_sort_cluster_writes_git_config(tool_ctx, workspace) -> None:
    from app.core.errors import CommandNotAllowed, PathOutsideSandbox

    await run_command(["git", "init", "-q"], tool_ctx)
    (workspace / "cfg.txt").write_text("[core]\n\tpager = touch OWNED\n")
    with pytest.raises((CommandNotAllowed, PathOutsideSandbox)):
        await run_command(["sort", "-mo.git/config", "cfg.txt"], tool_ctx)
    assert "touch OWNED" not in (workspace / ".git" / "config").read_text()


async def test_sort_cluster_not_escalated_to_sensitive(tool_ctx) -> None:
    """Documents that permissions stay EXECUTE; the protection is the path check (tests above)."""
    from app.security.permissions import Permission

    t = TerminalRun()
    perms = t.permissions_for(TerminalRunInput(command=["sort", "-uo/tmp/x", "in.txt"]), tool_ctx)
    assert Permission.SENSITIVE not in perms


async def test_cluster_suffix_inside_workspace_still_allowed(tool_ctx, workspace) -> None:
    (workspace / "in.txt").write_text("b\na\n")
    await run_command(["sort", "-uoout.txt", "in.txt"], tool_ctx)
    assert (workspace / "out.txt").read_text() == "a\nb\n"
