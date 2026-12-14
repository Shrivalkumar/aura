"""Development tools: git, test runners and build systems.

All commands go through :func:`app.tools.terminal.runner.run_command`, i.e. the
CommandPolicy allowlist, PathGuard, scrubbed env and process-group timeouts.
Git invocations additionally neutralize repo-config code-execution vectors
(hooks, fsmonitor, external diff, pager) and refuse repos outside the workspace.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AuraError, ToolError, ToolInputInvalid
from app.security.injection import wrap_untrusted
from app.security.permissions import Permission
from app.security.sandbox import scrubbed_env
from app.tools.base import Tool, ToolContext, ToolOutput, ToolSpec, Verification
from app.tools.terminal.runner import (
    CommandResult,
    effective_timeout,
    escalate_for_rule,
    get_policy,
    get_tool_settings,
    resolve_cwd,
    run_command,
    tail,
)
from app.tools.terminal.tools import (
    COMMAND_TOOL_TIMEOUT_S,
    CommandOutput,
    command_output_from,
    command_summary,
    verify_command_output,
)

_BRANCH_RE = re.compile(r"^(?!-)(?!.*\.\.)(?!.*//)(?!.*@\{)[A-Za-z0-9._/\-]{1,200}(?<![./])$")


def _git_failed(res: CommandResult, what: str) -> ToolError:
    return ToolError(
        f"{what} failed (exit {res.exit_code})",
        details={"exit_code": res.exit_code, "timed_out": res.timed_out, "stderr": tail(res.stderr, 1000)},
    )


# --------------------------------------------------------------------------- git_status


class GitPathInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(".", description="Directory inside the git repository, relative to the workspace root.")


class GitStatusOutput(ToolOutput):
    branch: str | None = None
    changes: list[dict[str, str]] = Field(default_factory=list, description="[{status, path}] (porcelain codes).")
    clean: bool = True
    raw: str = Field("", description="Porcelain output, wrapped as untrusted data.")


class GitStatus(Tool):
    spec: ClassVar[ToolSpec] = ToolSpec(
        name="git_status",
        description=(
            "Show the current branch and changed/untracked files of a git repository inside the workspace "
            "(git status --porcelain)."
        ),
        permissions=frozenset({Permission.READ}),
        category="development",
        timeout_s=60.0,
        idempotent=True,
    )
    Input: ClassVar[type[BaseModel]] = GitPathInput
    Output: ClassVar[type[ToolOutput]] = GitStatusOutput

    async def run(self, args: Any, ctx: ToolContext) -> ToolOutput:
        assert isinstance(args, GitPathInput)
        res = await run_command(["git", "status", "--porcelain=v1", "--branch"], ctx, cwd=args.path, timeout=50)
        if not res.ok:
            raise _git_failed(res, "git status")
        branch: str | None = None
        changes: list[dict[str, str]] = []
        for line in res.stdout.splitlines():
            if line.startswith("## "):
                branch = line[3:].split("...", 1)[0].strip()
                if branch.startswith("No commits yet on "):
                    branch = branch.removeprefix("No commits yet on ")
            elif len(line) > 3:
                changes.append({"status": line[:2], "path": line[3:]})
        summary = f"On branch {branch or '?'}; " + (
            "working tree clean" if not changes else f"{len(changes)} changed/untracked paths"
        )
        if changes:
            summary += "\n" + wrap_untrusted(
                "\n".join(f"{c['status']} {c['path']}" for c in changes[:100]), source="git_status"
            )
        return GitStatusOutput(
            summary=summary,
            branch=branch,
            changes=changes,
            clean=not changes,
            raw=wrap_untrusted(res.stdout, source="git_status", max_chars=50_000),
        )


# --------------------------------------------------------------------------- git_diff


class GitDiffInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(".", description="Directory inside the git repository, relative to the workspace root.")
    staged: bool = Field(False, description="Show staged changes (git diff --cached) instead of unstaged ones.")
    file: str | None = Field(None, description="Limit the diff to this file (relative to the workspace root).")
    stat_only: bool = Field(False, description="Only show a per-file summary (--stat).")


class GitDiffOutput(ToolOutput):
    diff: str = Field("", description="Diff text, wrapped as untrusted data.")
    truncated: bool = False
    empty: bool = True


class GitDiff(Tool):
    spec: ClassVar[ToolSpec] = ToolSpec(
        name="git_diff",
        description=(
            "Show uncommitted changes in a git repository inside the workspace (unstaged by default, staged "
            "with staged=true), optionally for a single file or as --stat summary."
        ),
        permissions=frozenset({Permission.READ}),
        category="development",
        timeout_s=60.0,
        idempotent=True,
    )
    Input: ClassVar[type[BaseModel]] = GitDiffInput
    Output: ClassVar[type[ToolOutput]] = GitDiffOutput

    async def run(self, args: Any, ctx: ToolContext) -> ToolOutput:
        assert isinstance(args, GitDiffInput)
        argv = ["git", "diff", "--no-ext-diff", "--no-color", "--no-textconv"]
        if args.staged:
            argv.append("--cached")
        if args.stat_only:
            argv.append("--stat")
        if args.file:
            argv += ["--", str(ctx.path_guard.resolve(args.file))]
        res = await run_command(argv, ctx, cwd=args.path, timeout=50)
        if not res.ok:
            raise _git_failed(res, "git diff")
        empty = not res.stdout.strip()
        files = len(re.findall(r"^diff --git ", res.stdout, flags=re.M))
        summary = "no changes" if empty else (f"diff touches {files} files" if files else "diff produced")
        if res.stdout_truncated:
            summary += " (truncated)"
        if not empty:
            summary += "\n" + wrap_untrusted(tail(res.stdout, 3000), source="git_diff")
        cap = int(get_tool_settings(ctx).max_output_bytes)
        return GitDiffOutput(
            summary=summary,
            diff=wrap_untrusted(res.stdout, source="git_diff", max_chars=cap),
            truncated=res.stdout_truncated,
            empty=empty,
        )


# --------------------------------------------------------------------------- git_create_branch


class GitCreateBranchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200, description="New branch name, e.g. 'feature/login-form'.")
    path: str = Field(".", description="Directory inside the git repository, relative to the workspace root.")
    checkout: bool = Field(True, description="Switch to the new branch after creating it.")


class GitBranchOutput(ToolOutput):
    branch: str
    checked_out: bool


class GitCreateBranch(Tool):
    spec: ClassVar[ToolSpec] = ToolSpec(
        name="git_create_branch",
        description="Create a new git branch from the current HEAD (and switch to it unless checkout=false).",
        permissions=frozenset({Permission.WRITE}),
        category="development",
        timeout_s=60.0,
        reversible=True,
        idempotent=False,
    )
    Input: ClassVar[type[BaseModel]] = GitCreateBranchInput
    Output: ClassVar[type[ToolOutput]] = GitBranchOutput

    async def run(self, args: Any, ctx: ToolContext) -> ToolOutput:
        assert isinstance(args, GitCreateBranchInput)
        if not _BRANCH_RE.match(args.name) or args.name.endswith(".lock"):
            raise ToolInputInvalid(f"invalid branch name: {args.name!r}")
        argv = ["git", "checkout", "-b", args.name] if args.checkout else ["git", "branch", args.name]
        res = await run_command(argv, ctx, cwd=args.path, timeout=50)
        if not res.ok:
            raise _git_failed(res, "git branch creation")
        return GitBranchOutput(
            summary=f"Created branch {args.name}" + (" and switched to it" if args.checkout else ""),
            branch=args.name,
            checked_out=args.checkout,
        )

    async def verify(self, args: Any, output: ToolOutput, ctx: ToolContext) -> Verification:
        assert isinstance(output, GitBranchOutput) and isinstance(args, GitCreateBranchInput)
        res = await run_command(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{output.branch}"], ctx, cwd=args.path, timeout=20
        )
        if not res.ok:
            return Verification(status="failed", detail=f"branch {output.branch} does not exist")
        if output.checked_out:
            head = await run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], ctx, cwd=args.path, timeout=20)
            current = head.stdout.strip()
            if current != output.branch:
                return Verification(status="failed", detail=f"HEAD is {current!r}, expected {output.branch!r}")
        return Verification(
            status="passed", detail=f"branch {output.branch} exists", evidence={"sha": res.stdout.strip()}
        )


# --------------------------------------------------------------------------- git_commit


class GitCommitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=5000, description="Commit message (required).")
    path: str = Field(".", description="Directory inside the git repository, relative to the workspace root.")
    paths: list[str] | None = Field(
        None, max_length=500, description="Files to stage before committing (relative to the workspace root)."
    )
    all: bool = Field(False, description="Stage all changes, including untracked files (git add -A), first.")


class GitCommitOutput(ToolOutput):
    commit: str | None = None
    head_before: str | None = None


class GitCommit(Tool):
    spec: ClassVar[ToolSpec] = ToolSpec(
        name="git_commit",
        description=(
            "Create a git commit in a repository inside the workspace. Optionally stage specific files (paths) "
            "or everything (all=true) first. Repository hooks are disabled."
        ),
        permissions=frozenset({Permission.WRITE}),
        category="development",
        timeout_s=90.0,
        reversible=True,
        idempotent=False,
    )
    Input: ClassVar[type[BaseModel]] = GitCommitInput
    Output: ClassVar[type[ToolOutput]] = GitCommitOutput

    async def run(self, args: Any, ctx: ToolContext) -> ToolOutput:
        assert isinstance(args, GitCommitInput)
        if not args.message.strip():
            raise ToolInputInvalid("commit message must not be empty")
        before = await run_command(["git", "rev-parse", "--verify", "--quiet", "HEAD"], ctx, cwd=args.path, timeout=20)
        head_before = before.stdout.strip() or None
        if args.paths:
            files = [str(ctx.path_guard.resolve(p)) for p in args.paths]
            res = await run_command(["git", "add", "--", *files], ctx, cwd=args.path, timeout=60)
            if not res.ok:
                raise _git_failed(res, "git add")
        if args.all:
            res = await run_command(["git", "add", "-A"], ctx, cwd=args.path, timeout=60)
            if not res.ok:
                raise _git_failed(res, "git add -A")
        # Message via stdin: never interpreted as a path/option and not visible in `ps`.
        res = await run_command(
            ["git", "commit", "--no-verify", "--file=-"],
            ctx,
            cwd=args.path,
            timeout=60,
            stdin=args.message.encode("utf-8"),
        )
        if not res.ok:
            raise _git_failed(res, "git commit")
        after = await run_command(["git", "rev-parse", "HEAD"], ctx, cwd=args.path, timeout=20)
        sha = after.stdout.strip() or None
        first_line = args.message.strip().splitlines()[0][:100]
        return GitCommitOutput(
            summary=f"Committed {sha[:10] if sha else '?'}: {first_line}", commit=sha, head_before=head_before
        )

    async def verify(self, args: Any, output: ToolOutput, ctx: ToolContext) -> Verification:
        assert isinstance(output, GitCommitOutput) and isinstance(args, GitCommitInput)
        res = await run_command(["git", "rev-parse", "HEAD"], ctx, cwd=args.path, timeout=20)
        head = res.stdout.strip()
        if not output.commit or head != output.commit or head == output.head_before:
            return Verification(
                status="failed", detail="HEAD did not advance to the new commit", evidence={"head": head}
            )
        return Verification(status="passed", detail=f"HEAD is {head[:10]}", evidence={"commit": head})


# --------------------------------------------------------------------------- run_tests

Runner = Literal["auto", "pytest", "npm", "ctest", "cargo", "go"]


def _read_package_scripts(d: Path) -> dict[str, Any]:
    pkg = d / "package.json"
    if not pkg.is_file():
        return {}
    try:
        data = json.loads(pkg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return scripts if isinstance(scripts, dict) else {}


def detect_test_runner(d: Path) -> str | None:
    if (d / "Cargo.toml").is_file():
        return "cargo"
    if (d / "go.mod").is_file():
        return "go"
    if "test" in _read_package_scripts(d):
        return "npm"
    py_markers = ("pytest.ini", "conftest.py", "tox.ini", "setup.cfg", "pyproject.toml")
    if any((d / m).is_file() for m in py_markers) or any(d.glob("test_*.py")) or any(d.glob("tests/test_*.py")):
        return "pytest"
    if (d / "CMakeLists.txt").is_file():
        return "ctest"
    return None


def argv_for_tests(runner: str, extra: list[str], build_dir: str) -> list[str]:
    match runner:
        case "pytest":
            # Prefer a `pytest` on the (scrubbed) PATH; fall back to the system interpreter.
            if shutil.which("pytest", path=scrubbed_env().get("PATH")):
                return ["pytest", "-q", *extra]
            return ["python3", "-m", "pytest", "-q", *extra]
        case "npm":
            return ["npm", "test", *(["--", *extra] if extra else [])]
        case "cargo":
            return ["cargo", "test", *extra]
        case "go":
            return ["go", "test", *(extra or ["./..."])]
        case "ctest":
            return ["ctest", "--test-dir", build_dir, "--output-on-failure", *extra]
    raise ToolInputInvalid(f"unknown test runner: {runner}")


def parse_test_counts(runner: str, text: str) -> dict[str, int | None]:
    counts: dict[str, int | None] = {"passed": None, "failed": None, "errors": None, "skipped": None}

    def _sum(pattern: str) -> int | None:
        found = re.findall(pattern, text, flags=re.I | re.M)
        return sum(int(x) for x in found) if found else None

    if runner == "pytest":
        summary_lines = [ln for ln in text.splitlines() if re.search(r"\d+ (passed|failed|error)", ln)]
        last = summary_lines[-1] if summary_lines else ""
        for key, word in (("passed", "passed"), ("failed", "failed"), ("errors", r"errors?"), ("skipped", "skipped")):
            m = re.search(rf"(\d+) {word}\b", last)
            counts[key] = int(m.group(1)) if m else (0 if last else None)
    elif runner == "npm":  # jest / vitest style
        m = re.search(r"Tests:\s+(.*)", text)
        if m:
            line = m.group(1)
            for key in ("passed", "failed", "skipped"):
                mm = re.search(rf"(\d+) {key}", line)
                counts[key] = int(mm.group(1)) if mm else 0
        else:
            counts["passed"] = _sum(r"(\d+) passing")
            counts["failed"] = _sum(r"(\d+) failing")
    elif runner == "cargo":
        counts["passed"] = _sum(r"test result: \w+\. (\d+) passed")
        counts["failed"] = _sum(r"test result: \w+\. \d+ passed; (\d+) failed")
        counts["skipped"] = _sum(r"test result: \w+\. \d+ passed; \d+ failed; (\d+) ignored")
    elif runner == "go":
        passed = len(re.findall(r"^--- PASS", text, flags=re.M)) + len(re.findall(r"^ok\s", text, flags=re.M))
        failed = len(re.findall(r"^--- FAIL", text, flags=re.M)) + len(re.findall(r"^FAIL\s", text, flags=re.M))
        counts["passed"], counts["failed"] = passed, failed
    elif runner == "ctest":
        m = re.search(r"(\d+)% tests passed, (\d+) tests failed out of (\d+)", text)
        if m:
            total, failed = int(m.group(3)), int(m.group(2))
            counts["passed"], counts["failed"] = total - failed, failed
    return counts


class RunTestsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(".", description="Project directory, relative to the workspace root.")
    runner: Runner = Field(
        "auto", description="Test runner; 'auto' detects from project files (Cargo.toml, go.mod, package.json, ...)."
    )
    args: list[str] = Field(
        default_factory=list, max_length=50, description="Extra arguments, e.g. a test file or '-k name' selector."
    )
    build_dir: str = Field("build", description="CMake build directory (ctest only), relative to path.")
    timeout_s: float | None = Field(None, gt=0, description="Timeout in seconds (capped by the server limit).")


class RunTestsOutput(CommandOutput):
    runner: str = ""
    passed: int | None = None
    failed: int | None = None
    errors: int | None = None
    skipped: int | None = None


def _resolve_runner(args: RunTestsInput, ctx: ToolContext) -> tuple[str, list[str], Path]:
    cwd = resolve_cwd(ctx, args.path)
    runner = args.runner if args.runner != "auto" else detect_test_runner(cwd)
    if runner is None:
        raise ToolInputInvalid(
            "could not detect a test runner (no Cargo.toml, go.mod, package.json test script, pytest config or "
            "CMakeLists.txt); pass runner explicitly"
        )
    return runner, argv_for_tests(runner, list(args.args), args.build_dir), cwd


class RunTests(Tool):
    spec: ClassVar[ToolSpec] = ToolSpec(
        name="run_tests",
        description=(
            "Run a project's test suite (pytest, npm test, cargo test, go test or ctest; auto-detected from project "
            "files unless runner is given) and report exit code and pass/fail counts. Failing tests are a result "
            "(verification fails), not a tool error. Output is untrusted data."
        ),
        permissions=frozenset({Permission.EXECUTE}),
        category="development",
        timeout_s=COMMAND_TOOL_TIMEOUT_S,
        reversible=True,
        idempotent=True,
    )
    Input: ClassVar[type[BaseModel]] = RunTestsInput
    Output: ClassVar[type[ToolOutput]] = RunTestsOutput

    def permissions_for(self, args: Any, ctx: ToolContext) -> frozenset[Permission]:
        try:
            _runner, argv, _cwd = _resolve_runner(args, ctx)
            rule = get_policy(ctx).check(argv)
        except AuraError:
            return self.spec.permissions
        return escalate_for_rule(self.spec.permissions, rule, ctx, argv)

    async def run(self, args: Any, ctx: ToolContext) -> ToolOutput:
        assert isinstance(args, RunTestsInput)
        runner, argv, cwd = _resolve_runner(args, ctx)
        res = await run_command(argv, ctx, cwd=cwd, timeout=args.timeout_s)
        counts = parse_test_counts(runner, res.stdout + "\n" + res.stderr)
        status = "PASSED" if res.ok and not counts.get("failed") else "FAILED"
        count_txt = ", ".join(f"{v} {k}" for k, v in counts.items() if v is not None) or "counts unavailable"
        summary = f"Tests {status} ({runner}): {count_txt}\n" + command_summary(res)
        return RunTestsOutput(
            summary=summary, runner=runner, **counts, **command_output_from(res, ctx, f"run_tests:{runner}")
        )

    async def verify(self, args: Any, output: ToolOutput, ctx: ToolContext) -> Verification:
        assert isinstance(output, RunTestsOutput)
        v = verify_command_output(output, label="test run")
        if v.status == "passed" and output.failed:
            return Verification(status="failed", detail=f"{output.failed} tests failed", evidence=v.evidence)
        return v


# --------------------------------------------------------------------------- run_build

BuildSystem = Literal["auto", "cmake", "npm", "cargo", "make"]


def detect_build_system(d: Path) -> str | None:
    if (d / "CMakeLists.txt").is_file():
        return "cmake"
    if (d / "Cargo.toml").is_file():
        return "cargo"
    if "build" in _read_package_scripts(d):
        return "npm"
    if (d / "Makefile").is_file() or (d / "makefile").is_file():
        return "make"
    return None


def build_steps(system: str, build_dir: str, target: str | None) -> list[list[str]]:
    match system:
        case "cmake":
            build = ["cmake", "--build", build_dir, *(["--target", target] if target else [])]
            return [["cmake", "-S", ".", "-B", build_dir], build]
        case "npm":
            return [["npm", "run", target or "build"]]
        case "cargo":
            return [["cargo", "build"]]
        case "make":
            return [["make", *([target] if target else [])]]
    raise ToolInputInvalid(f"unknown build system: {system}")


class RunBuildInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(".", description="Project directory, relative to the workspace root.")
    system: BuildSystem = Field("auto", description="Build system; 'auto' detects from project files.")
    build_dir: str = Field("build", description="CMake build directory, relative to path.")
    target: str | None = Field(
        None, max_length=200, description="Optional target (cmake --target / make target / npm script name)."
    )
    timeout_s: float | None = Field(None, gt=0, description="Total timeout in seconds (capped by the server limit).")


class RunBuildOutput(CommandOutput):
    system: str = ""
    steps_run: int = 0


def _resolve_build(args: RunBuildInput, ctx: ToolContext) -> tuple[str, list[list[str]], Path]:
    cwd = resolve_cwd(ctx, args.path)
    system = args.system if args.system != "auto" else detect_build_system(cwd)
    if system is None:
        raise ToolInputInvalid("could not detect a build system (CMakeLists.txt, Cargo.toml, package.json, Makefile)")
    if args.target is not None and (args.target.startswith("-") or not re.match(r"^[\w.:/\-]+$", args.target)):
        raise ToolInputInvalid(f"invalid build target: {args.target!r}")
    return system, build_steps(system, args.build_dir, args.target), cwd


class RunBuild(Tool):
    spec: ClassVar[ToolSpec] = ToolSpec(
        name="run_build",
        description=(
            "Build a project (CMake configure+build, cargo build, npm run build, or make; auto-detected unless "
            "system is given). Reports exit code and compiler output. Output is untrusted data."
        ),
        permissions=frozenset({Permission.EXECUTE}),
        category="development",
        timeout_s=COMMAND_TOOL_TIMEOUT_S,
        reversible=False,
        idempotent=True,
    )
    Input: ClassVar[type[BaseModel]] = RunBuildInput
    Output: ClassVar[type[ToolOutput]] = RunBuildOutput

    def permissions_for(self, args: Any, ctx: ToolContext) -> frozenset[Permission]:
        try:
            _system, steps, _cwd = _resolve_build(args, ctx)
            perms = self.spec.permissions
            policy = get_policy(ctx)
            for argv in steps:
                perms = escalate_for_rule(perms, policy.check(argv), ctx, argv)
        except AuraError:
            return self.spec.permissions
        return perms

    async def run(self, args: Any, ctx: ToolContext) -> ToolOutput:
        assert isinstance(args, RunBuildInput)
        system, steps, cwd = _resolve_build(args, ctx)
        deadline = time.monotonic() + effective_timeout(ctx, args.timeout_s)
        res: CommandResult | None = None
        n = 0
        for argv in steps:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            res = await run_command(argv, ctx, cwd=cwd, timeout=remaining)
            n += 1
            if not res.ok:
                break
        if res is None:
            raise ToolError("build timed out before it started")
        if n < len(steps) and res.ok:  # ran out of time between steps
            res.timed_out, res.exit_code = True, None
        summary = f"Build ({system}) {'succeeded' if res.ok else 'FAILED'} after {n}/{len(steps)} steps\n"
        summary += command_summary(res)
        return RunBuildOutput(summary=summary, system=system, steps_run=n, **command_output_from(res, ctx, "run_build"))

    async def verify(self, args: Any, output: ToolOutput, ctx: ToolContext) -> Verification:
        assert isinstance(output, RunBuildOutput)
        return verify_command_output(output, label="build")


def build_development_tools() -> list[Tool]:
    return [GitStatus(), GitDiff(), GitCreateBranch(), GitCommit(), RunTests(), RunBuild()]
