"""Shared, hardened subprocess runner used by terminal and development tools.

Every command that AURA executes on behalf of the model goes through
:func:`run_command`, which enforces the domain constraints:

* the command is parsed to argv (never a shell) and checked against ``CommandPolicy``;
* every argv element that looks like a path must resolve inside the workspace
  (``PathGuard``), as must any argument that names an existing file or symlink;
* the working directory must be inside the workspace;
* the environment is scrubbed (``scrubbed_env``) so secrets are not inherited;
* the process runs in its own session/process group, and the *whole group* is
  killed on timeout or cancellation;
* captured output is capped at ``settings.max_output_bytes`` per stream;
* the timeout is capped at ``settings.command_timeout_s``.

Approval/policy decisions are NOT made here; that is the ActionExecutor's job.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config.settings import Settings, get_settings
from app.core.errors import CommandNotAllowed, PathOutsideSandbox, ToolError
from app.security.permissions import Permission
from app.security.sandbox import CommandPolicy, CommandRule, scrubbed_env
from app.tools.base import ToolContext

# Interpreters whose short options can be clustered (``python3 -Bc code``).
_CLUSTERING_INTERPRETERS = frozenset({"python", "python3", "node"})

# Defense in depth on top of CommandRule.denied_args: options that make an
# otherwise "safe" allowlisted binary execute another program or load code.
_COMPILER_DENIED_PREFIXES = ("-wrapper", "-fplugin", "-specs", "--specs", "-B", "@", "-fuse-ld", "--ld-path")
EXTRA_DENIED_ARG_PREFIXES: dict[str, tuple[str, ...]] = {
    "gcc": _COMPILER_DENIED_PREFIXES,
    "g++": _COMPILER_DENIED_PREFIXES,
    "clang++": _COMPILER_DENIED_PREFIXES,
    "sort": ("--compress-program",),
    "git": ("--ext-diff", "--exec-path", "--git-dir", "--work-tree", "--namespace"),
}

# (binary, subcommand) pairs that execute project code although the contract
# rule does not flag them as arbitrary_code (e.g. setup.py during pip install).
ARBITRARY_CODE_SUBCOMMANDS: frozenset[tuple[str, str]] = frozenset({("pip", "install")})

_KILL_GRACE_S = 2.0
_READ_CHUNK = 65_536


@dataclass
class CommandResult:
    argv: list[str]
    cwd: str
    exit_code: int | None
    stdout: str
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    duration_s: float
    timed_out: bool

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def get_tool_settings(ctx: ToolContext) -> Settings:
    s = ctx.settings
    return s if isinstance(s, Settings) else get_settings()


def get_policy(ctx: ToolContext) -> CommandPolicy:
    return CommandPolicy(allow_network=get_tool_settings(ctx).allow_network_for_commands)


def escalate_for_rule(
    base: frozenset[Permission], rule: CommandRule, ctx: ToolContext, argv: list[str] | None = None
) -> frozenset[Permission]:
    """Escalate permissions for a command rule (arbitrary code / network)."""
    perms = set(base)
    arbitrary = rule.arbitrary_code or (
        argv is not None and len(argv) > 1 and (argv[0], argv[1]) in ARBITRARY_CODE_SUBCOMMANDS
    )
    if arbitrary and not get_tool_settings(ctx).sandboxed:
        perms.add(Permission.SENSITIVE)
    if rule.network or (argv is not None and rule.needs_network(argv)):
        perms.add(Permission.EXTERNAL)
    return frozenset(perms)


def resolve_cwd(ctx: ToolContext, cwd: str | os.PathLike[str] | None) -> Path:
    resolved = ctx.path_guard.resolve(cwd if cwd not in (None, "") else ".", must_exist=True)
    if not resolved.is_dir():
        raise ToolError(f"working directory is not a directory: {cwd}", details={"cwd": str(cwd)})
    if ".git" in resolved.parts:
        raise CommandNotAllowed("commands may not run inside a .git directory", details={"cwd": str(cwd)})
    return resolved


# --------------------------------------------------------------------------- validation


def _path_candidates(arg: str) -> list[str]:
    """Substrings of ``arg`` that may be interpreted as a path by the target program."""
    cands = [arg]
    if arg.startswith("-"):
        if "=" in arg:
            cands.append(arg.split("=", 1)[1])
        if not arg.startswith("--") and len(arg) > 2:
            # A short-option cluster may carry an attached value after ANY option letter:
            # -o/etc/x, but also -uo/etc/x or -mo.git/config (SEC-1). Check every suffix.
            cands.extend(arg[i:] for i in range(2, len(arg)))
    return [c for c in cands if c]


def _looks_like_path(s: str) -> bool:
    if s.startswith(("/", "~", "\\")):
        return True
    parts = s.replace("\\", "/").split("/")
    return ".." in parts


def validate_argv_paths(argv: list[str], ctx: ToolContext, cwd: Path) -> None:
    """Every path-like argv element must resolve inside the workspace.

    Also resolves plain arguments that name an existing file/symlink relative to
    ``cwd`` so that a symlink pointing outside the workspace (or a protected name
    like ``.env``) cannot be read via e.g. ``cat link``.
    """
    for arg in argv[1:]:
        if "\x00" in arg:
            raise CommandNotAllowed("NUL bytes are not allowed in arguments")
        for cand in _path_candidates(arg):
            target: Path | None = None
            if _looks_like_path(cand):
                target = Path(cand).expanduser()
                if not target.is_absolute():
                    target = cwd / target
            else:
                lexical = cwd / cand
                try:
                    if lexical.is_symlink() or lexical.exists():
                        target = lexical
                except (OSError, ValueError):
                    target = None
            if ".git" in Path(cand).parts:
                # Writing into .git (config, hooks) is a code-execution vector for later git calls.
                raise CommandNotAllowed(f"arguments may not refer to .git internals: {arg}")
            if target is None:
                continue
            try:
                ctx.path_guard.resolve(target)
            except PathOutsideSandbox as e:
                raise PathOutsideSandbox(
                    f"argument refers to a path outside the workspace: {arg}",
                    details={"argument": arg, **e.details},
                ) from e


def _check_clustered_short_flags(argv: list[str], rule: CommandRule) -> None:
    """Defeat ``python3 -Bc code`` / ``node -pe code`` style bypasses of denied flags."""
    if argv[0] not in _CLUSTERING_INTERPRETERS:
        return
    letters = {d[1] for d in rule.denied_args if len(d) == 2 and d[0] == "-" and d[1] != "-"}
    for arg in argv[1:]:
        if not arg.startswith("-") or arg == "-":
            break  # first positional (script) ends interpreter options
        if arg.startswith("--"):
            continue
        if any(ch in letters for ch in arg[1:]):
            raise CommandNotAllowed(f"argument not allowed for {argv[0]}: {arg}")


def prepare_command(
    command: str | list[str], ctx: ToolContext, cwd: Path | None = None
) -> tuple[list[str], CommandRule]:
    """Parse + policy-check + path-check a command. Raises CommandNotAllowed / PathOutsideSandbox."""
    policy = get_policy(ctx)
    argv = policy.parse(command)
    rule = policy.check(argv)  # also refuses networked commands unless allow_network is enabled
    _check_clustered_short_flags(argv, rule)
    for arg in argv[1:]:
        if arg.startswith(EXTRA_DENIED_ARG_PREFIXES.get(argv[0], ())):
            raise CommandNotAllowed(f"argument not allowed for {argv[0]}: {arg}")
    validate_argv_paths(argv, ctx, cwd if cwd is not None else ctx.path_guard.default_root)
    return argv, rule


# --------------------------------------------------------------------------- git hardening


def _workspace_root_for(ctx: ToolContext, path: Path) -> Path:
    for r in ctx.path_guard.roots:
        if path == r or path.is_relative_to(r):
            return r
    return ctx.path_guard.default_root


# Config overrides applied to every git invocation (as GIT_CONFIG_KEY_n/VALUE_n,
# i.e. the "command" scope, which outranks repository-local config).
GIT_CONFIG_OVERRIDES: dict[str, str] = {
    "core.fsmonitor": "false",
    "core.hooksPath": os.devnull,
    "core.pager": "cat",
    "core.editor": "true",
    "sequence.editor": "true",
    "core.askPass": "",
    "core.sshCommand": "false",
    "core.gitProxy": "",
    "core.attributesFile": os.devnull,
    "diff.external": "",
    "protocol.ext.allow": "never",
    "credential.helper": "",
    "commit.gpgSign": "false",
    "tag.gpgSign": "false",
}


def git_env(ctx: ToolContext, cwd: Path) -> dict[str, str]:
    """Environment overrides that neutralize repo-config code execution vectors."""
    root = _workspace_root_for(ctx, cwd)
    env: dict[str, str] = {
        "GIT_CEILING_DIRECTORIES": str(root.parent),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PAGER": "cat",
        "GIT_EDITOR": "true",
        "GIT_SEQUENCE_EDITOR": "true",
        "GIT_ASKPASS": "",
        "SSH_ASKPASS": "",
        "GIT_SSH_COMMAND": "false",
        "GIT_EXTERNAL_DIFF": "",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": str(len(GIT_CONFIG_OVERRIDES)),
    }
    for i, (k, v) in enumerate(GIT_CONFIG_OVERRIDES.items()):
        env[f"GIT_CONFIG_KEY_{i}"] = k
        env[f"GIT_CONFIG_VALUE_{i}"] = v
    if not _user_has_git_identity():
        # Fresh sandboxes have no identity and `git config` is not allowlisted, so commits would always
        # fail. Supply a neutral identity ONLY when the user has none (their global identity always wins).
        env.update(_FALLBACK_GIT_IDENTITY)
    return env


_FALLBACK_GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "AURA Agent",
    "GIT_AUTHOR_EMAIL": "aura-agent@localhost",
    "GIT_COMMITTER_NAME": "AURA Agent",
    "GIT_COMMITTER_EMAIL": "aura-agent@localhost",
}


@functools.lru_cache(maxsize=1)
def _user_has_git_identity() -> bool:
    if os.environ.get("GIT_AUTHOR_EMAIL") or os.environ.get("EMAIL"):
        return True
    git = shutil.which("git")
    if git is None:
        return True  # nothing to configure
    try:
        res = subprocess.run(  # argv only, no shell; reads the user's own global config
            [git, "config", "--global", "--get", "user.email"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(res.stdout.strip())


# Repository-controlled config (local/worktree scope, including files it pulls in
# via include.path) is attacker-writable: a cloned or downloaded project can ship
# a .git/config. Keys that make git spawn a program are refused outright, because
# drivers such as ``filter.<name>.clean`` are named by the repo and cannot be
# neutralized with a fixed set of overrides.
_GIT_DANGEROUS_SECTIONS = frozenset({"alias", "pager", "include", "includeif"})
_GIT_DANGEROUS_LAST = frozenset(
    {
        "clean",
        "smudge",
        "process",
        "textconv",
        "command",
        "cmd",
        "driver",
        "program",
        "helper",
        "editor",
        "pager",
        "external",
        "fsmonitor",
        "sshcommand",
        "askpass",
        "hookspath",
        "gitproxy",
        "uploadpack",
        "receivepack",
        "packobjectshook",
        "alternaterefscommand",
        "attributesfile",
        "templatedir",
        "browser",
    }
)
_GIT_REPO_SCOPES = frozenset({"local", "worktree"})


def dangerous_git_config_keys(listing: str) -> list[str]:
    """Return repo-scoped keys from ``git config --list --show-scope -z`` output that can run programs."""
    tokens = listing.split("\0")
    found: list[str] = []
    for scope, entry in zip(tokens[0::2], tokens[1::2], strict=False):
        if scope not in _GIT_REPO_SCOPES:
            continue
        key, _, value = entry.partition("\n")
        parts = key.lower().split(".")
        section, last = parts[0], parts[-1]
        dangerous = (
            section in _GIT_DANGEROUS_SECTIONS
            or last in _GIT_DANGEROUS_LAST
            or (section == "submodule" and last == "update" and value.lstrip().startswith("!"))
        )
        if dangerous:
            found.append(key)
    return found


async def git_config_preflight(ctx: ToolContext, cwd: Path) -> None:
    """Refuse to run git when the repository's own config defines program-spawning keys."""
    env = {**scrubbed_env(), **git_env(ctx, cwd)}
    res = await _exec(
        ["git", "config", "--list", "--show-scope", "-z"],
        cwd=cwd,
        env=env,
        timeout=15.0,
        max_bytes=262_144,
    )
    if res.exit_code != 0 or res.stdout_truncated:
        raise CommandNotAllowed(
            "could not verify the repository's git config; refusing to run git",
            details={"cwd": ctx.path_guard.relative(cwd), "stderr": res.stderr[-500:]},
        )
    bad = dangerous_git_config_keys(res.stdout)
    if bad:
        raise CommandNotAllowed(
            "the repository's git config defines keys that can execute programs "
            f"({', '.join(sorted(set(bad))[:10])}); refusing to run git. Remove them from .git/config first.",
            details={"cwd": ctx.path_guard.relative(cwd), "keys": sorted(set(bad))},
        )


async def ensure_git_repo_inside_workspace(ctx: ToolContext, cwd: Path) -> Path:
    """Return the repo top-level; raise if the repo (or its git dir) is outside the workspace."""
    env = {**scrubbed_env(), **git_env(ctx, cwd)}
    res = await _exec(
        ["git", "rev-parse", "--show-toplevel", "--absolute-git-dir"],
        cwd=cwd,
        env=env,
        timeout=15.0,
        max_bytes=16_384,
    )
    if res.exit_code != 0:
        raise ToolError(
            "not a git repository inside the workspace",
            details={"cwd": ctx.path_guard.relative(cwd), "stderr": res.stderr[-500:]},
        )
    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    if len(lines) < 2:
        raise ToolError("could not determine git repository location")
    top, git_dir = lines[0], lines[1]
    try:
        ctx.path_guard.resolve(top)
        ctx.path_guard.resolve(git_dir)
    except PathOutsideSandbox as e:
        raise PathOutsideSandbox("git repository is outside the workspace", details=e.details) from e
    return Path(top)


# --------------------------------------------------------------------------- execution


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


async def _read_capped(stream: asyncio.StreamReader | None, max_bytes: int) -> tuple[bytes, bool]:
    if stream is None:
        return b"", False
    buf = bytearray()
    truncated = False
    while True:
        chunk = await stream.read(_READ_CHUNK)
        if not chunk:
            break
        room = max_bytes - len(buf)
        if room > 0:
            buf.extend(chunk[:room])
        if len(chunk) > room:
            truncated = True  # keep draining so the child never blocks on a full pipe
    return bytes(buf), truncated


async def _exec(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
    max_bytes: int,
    stdin: bytes | None = None,
) -> CommandResult:
    """Spawn argv (no shell) in its own process group and collect capped output."""
    start = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            env=env,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except FileNotFoundError as e:
        raise ToolError(f"command not found on this system: {argv[0]}", details={"binary": argv[0]}) from e
    except PermissionError as e:
        raise ToolError(f"command is not executable: {argv[0]}", details={"binary": argv[0]}) from e

    async def _feed() -> None:
        if stdin is None or proc.stdin is None:
            return
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            proc.stdin.write(stdin)
            await proc.stdin.drain()
        proc.stdin.close()

    out_task = asyncio.ensure_future(_read_capped(proc.stdout, max_bytes))
    err_task = asyncio.ensure_future(_read_capped(proc.stderr, max_bytes))
    feed_task = asyncio.ensure_future(_feed())
    wait_task = asyncio.ensure_future(proc.wait())
    tasks = {out_task, err_task, feed_task, wait_task}
    timed_out = False
    try:
        _done, pending = await asyncio.wait(tasks, timeout=timeout)
        if pending:
            # Either the process is still running, or it exited but something it
            # spawned still holds the pipes open. Both mean the command overran.
            timed_out = not wait_task.done()
            _kill_group(proc)
            await asyncio.wait(pending, timeout=_KILL_GRACE_S)
    except BaseException:
        # Cancellation (executor timeout / kill switch) or unexpected error: kill the group.
        _kill_group(proc)
        for t in tasks:
            t.cancel()
        raise
    finally:
        # Reap any background children the command left behind in its group.
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        for t in (feed_task,):
            if not t.done():
                t.cancel()
    if not wait_task.done():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(wait_task), timeout=_KILL_GRACE_S)

    def _result(task: asyncio.Future[tuple[bytes, bool]]) -> tuple[str, bool]:
        if task.done() and not task.cancelled() and task.exception() is None:
            data, trunc = task.result()
            return data.decode("utf-8", errors="replace"), trunc
        task.cancel()
        return "", True

    stdout, out_trunc = _result(out_task)
    stderr, err_trunc = _result(err_task)
    return CommandResult(
        argv=list(argv),
        cwd=str(cwd),
        exit_code=None if timed_out else proc.returncode,
        stdout=stdout,
        stderr=stderr,
        stdout_truncated=out_trunc,
        stderr_truncated=err_trunc,
        duration_s=round(time.monotonic() - start, 3),
        timed_out=timed_out,
    )


def effective_timeout(ctx: ToolContext, timeout: float | None) -> float:
    cap = float(get_tool_settings(ctx).command_timeout_s)
    if timeout is None or timeout <= 0:
        return cap
    return min(float(timeout), cap)


async def run_command(
    argv: str | list[str],
    ctx: ToolContext,
    cwd: str | os.PathLike[str] | None = None,
    timeout: float | None = None,
    *,
    stdin: bytes | None = None,
    extra_env: dict[str, Any] | None = None,
) -> CommandResult:
    """Run an allowlisted command safely inside the workspace.

    A nonzero exit code is a *result*, not an exception. Policy violations raise
    ``CommandNotAllowed`` / ``PathOutsideSandbox``; a missing binary raises ``ToolError``.
    """
    settings = get_tool_settings(ctx)
    cwd_path = resolve_cwd(ctx, cwd)
    parsed, _rule = prepare_command(argv, ctx, cwd_path)
    env = scrubbed_env()
    if parsed[0] == "git":
        env.update(git_env(ctx, cwd_path))
        if len(parsed) < 2 or parsed[1] != "init":
            await ensure_git_repo_inside_workspace(ctx, cwd_path)
        await git_config_preflight(ctx, cwd_path)
    if extra_env:
        env.update({str(k): str(v) for k, v in extra_env.items()})
    if parsed[0] == "git":
        env.update(git_env(ctx, cwd_path))  # callers' extra_env may never weaken git hardening
    return await _exec(
        parsed,
        cwd=cwd_path,
        env=env,
        timeout=effective_timeout(ctx, timeout),
        max_bytes=int(settings.max_output_bytes),
        stdin=stdin,
    )


async def run_fixed_argv(argv: list[str], ctx: ToolContext, timeout: float = 10.0) -> CommandResult:
    """Run a *hard-coded* argv (never model-controlled) with the same isolation.

    Used for diagnostics like ``docker --version`` whose binary is not on the
    command allowlist. Callers must never pass model-provided arguments here.
    """
    return await _exec(
        argv,
        cwd=ctx.path_guard.default_root,
        env=scrubbed_env(),
        timeout=timeout,
        max_bytes=16_384,
    )


def tail(text: str, n: int = 2000) -> str:
    return text if len(text) <= n else "..." + text[-n:]
