"""Filesystem sandbox and command policy.

PathGuard confines every filesystem path to the configured workspace roots.
Paths are resolved (following symlinks) *before* the containment check so a
symlink inside the workspace pointing outside of it is rejected.

CommandPolicy parses commands into argv (never invokes a shell) and allows only
binaries on an explicit allowlist, with per-binary argument restrictions.
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from app.core.errors import CommandNotAllowed, PathOutsideSandbox

# Paths that must never be accessible even if a misconfigured workspace contains them.
_FORBIDDEN_NAMES = FORBIDDEN_NAMES = {
    ".ssh",
    ".aws",
    ".gnupg",
    ".netrc",
    ".docker",
    ".kube",
    ".env",
    ".git-credentials",
}


def is_forbidden_name(name: str) -> bool:
    """True for credential/config names that must never be accessed (e.g. .ssh, .env)."""
    return name in _FORBIDDEN_NAMES


class PathGuard:
    """Confines paths to workspace roots.

    ``protected`` directories (AURA's own installation and data) are refused even when they lie
    inside an allowed root, e.g. a user who allows ``~/Desktop`` while AURA lives in
    ``~/Desktop/AURA``: the agent must never be able to edit its own code, config or database.
    A workspace root that itself lies inside a protected directory (the default
    ``backend/data/workspace``) stays usable.
    """

    def __init__(self, roots: list[Path], protected: list[Path] | None = None) -> None:
        if not roots:
            raise ValueError("PathGuard requires at least one workspace root")
        self.roots = [r.expanduser().resolve() for r in roots]
        self.protected = [p.expanduser().resolve() for p in (protected or [])]
        for r in self.roots:
            r.mkdir(parents=True, exist_ok=True)

    def _in_protected(self, resolved: Path) -> bool:
        for prot in self.protected:
            inside = resolved == prot or resolved.is_relative_to(prot)
            # allowed only through a workspace root that is itself inside the protected dir
            via_inner_root = any(
                (r == prot or r.is_relative_to(prot)) and (resolved == r or resolved.is_relative_to(r))
                for r in self.roots
            )
            if inside and not via_inner_root:
                return True
        return False

    @property
    def default_root(self) -> Path:
        return self.roots[0]

    def resolve(self, path: str | os.PathLike[str], *, must_exist: bool = False) -> Path:
        raw = Path(path).expanduser()
        candidate = raw if raw.is_absolute() else self.default_root / raw
        # strict=False resolves symlinks of existing components and normalizes '..'
        resolved = candidate.resolve(strict=False)
        if not any(resolved == r or resolved.is_relative_to(r) for r in self.roots):
            raise PathOutsideSandbox(
                f"path is outside the allowed workspace: {path}",
                details={"path": str(path), "workspace_roots": [str(r) for r in self.roots]},
            )
        rel_parts = next(
            resolved.relative_to(r).parts for r in self.roots if resolved == r or resolved.is_relative_to(r)
        )
        if any(part in _FORBIDDEN_NAMES for part in rel_parts):
            raise PathOutsideSandbox(f"access to protected path is forbidden: {path}", details={"path": str(path)})
        if self._in_protected(resolved):
            raise PathOutsideSandbox(
                f"access to AURA's own installation/data is forbidden: {path}", details={"path": str(path)}
            )
        if must_exist and not resolved.exists():
            from app.core.errors import NotFoundError

            raise NotFoundError(f"path does not exist: {path}", details={"path": str(path)})
        return resolved

    def relative(self, path: Path) -> str:
        for r in self.roots:
            if path == r or path.is_relative_to(r):
                rel = path.relative_to(r)
                return str(rel) if str(rel) != "." else "."
        return str(path)


@dataclass(frozen=True)
class CommandRule:
    """Allowlist entry for one binary.

    ``allowed_subcommands``: if set, argv[1] must be one of these.
    ``denied_args``: substrings that are rejected anywhere in argv[1:].
    """

    binary: str
    allowed_subcommands: frozenset[str] | None = None
    denied_args: frozenset[str] = field(default_factory=frozenset)
    # True if the command needs network egress. With ``network_subcommands`` unset,
    # every invocation counts as networked; otherwise only those subcommands do.
    network: bool = False
    # Subcommands (argv[1]) that need network egress. These are refused by
    # ``CommandPolicy.check`` unless ``allow_network`` is enabled.
    network_subcommands: frozenset[str] | None = None
    # True if the command can execute arbitrary (agent-written) code. Such commands
    # require human approval unless AURA runs inside its sandbox container/VM.
    arbitrary_code: bool = False

    def needs_network(self, argv: list[str]) -> bool:
        """True if this invocation needs network egress."""
        sub = argv[1] if len(argv) > 1 else None
        if self.network_subcommands is not None:
            return sub in self.network_subcommands
        return self.network


_SHELL_METACHARS = set(";|&`$<>\n\r")

DEFAULT_RULES: dict[str, CommandRule] = {
    r.binary: r
    for r in [
        CommandRule("ls"),
        CommandRule("cat"),
        CommandRule("head"),
        CommandRule("tail"),
        CommandRule("wc"),
        CommandRule("echo"),
        CommandRule("pwd"),
        CommandRule("mkdir"),
        CommandRule("touch"),
        CommandRule("cp", denied_args=frozenset({"--remove-destination"})),
        CommandRule("mv"),
        CommandRule("grep"),
        CommandRule("find", denied_args=frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint"})),
        CommandRule("diff"),
        CommandRule("sort", denied_args=frozenset({"--compress-program"})),
        CommandRule("uniq"),
        CommandRule("tree"),
        CommandRule("which"),
        CommandRule("uname"),
        CommandRule("date"),
        CommandRule("ps"),
        CommandRule("env", allowed_subcommands=frozenset()),  # bare `env` only (secrets scrubbed)
        CommandRule("python3", denied_args=frozenset({"-c"}), arbitrary_code=True),
        CommandRule("python", denied_args=frozenset({"-c"}), arbitrary_code=True),
        CommandRule("pytest", arbitrary_code=True),
        CommandRule(
            "pip",
            allowed_subcommands=frozenset({"list", "show", "freeze", "install"}),
            network=True,
            network_subcommands=frozenset({"install", "download", "wheel", "search", "index"}),
            arbitrary_code=True,
        ),
        CommandRule("node", denied_args=frozenset({"-e", "--eval", "-p", "--print"}), arbitrary_code=True),
        CommandRule(
            "npm",
            allowed_subcommands=frozenset({"test", "run", "install", "ci", "ls", "init"}),
            network=True,
            network_subcommands=frozenset(
                {"install", "i", "add", "ci", "update", "upgrade", "publish", "exec", "x", "create", "audit"}
            ),
            arbitrary_code=True,
        ),
        CommandRule(
            "git",
            allowed_subcommands=frozenset(
                {
                    "status",
                    "diff",
                    "log",
                    "branch",
                    "checkout",
                    "switch",
                    "add",
                    "commit",
                    "init",
                    "show",
                    "rev-parse",
                    "stash",
                }
            ),
            denied_args=frozenset({"--upload-pack", "--exec", "-c", "core.sshCommand"}),
            # Not allowlisted today, but refused without network permission should a
            # deployment add them to a custom rule set.
            network_subcommands=frozenset(
                {"clone", "fetch", "pull", "push", "ls-remote", "submodule", "remote", "archive", "request-pull"}
            ),
        ),
        CommandRule("cmake", arbitrary_code=True),
        CommandRule("make", arbitrary_code=True),
        CommandRule("ctest", arbitrary_code=True),
        CommandRule("g++", arbitrary_code=True),
        CommandRule("gcc", arbitrary_code=True),
        CommandRule("clang++", arbitrary_code=True),
        CommandRule(
            "cargo",
            allowed_subcommands=frozenset({"build", "test", "check", "new", "init", "run", "fmt"}),
            arbitrary_code=True,
        ),
        CommandRule(
            "go",
            allowed_subcommands=frozenset({"build", "test", "vet", "run", "mod", "version", "fmt"}),
            arbitrary_code=True,
        ),
    ]
}


class CommandPolicy:
    def __init__(self, rules: dict[str, CommandRule] | None = None, allow_network: bool = False) -> None:
        self.rules = rules if rules is not None else dict(DEFAULT_RULES)
        self.allow_network = allow_network

    def parse(self, command: str | list[str]) -> list[str]:
        if isinstance(command, list):
            argv = [str(a) for a in command]
        else:
            if any(c in _SHELL_METACHARS for c in command):
                raise CommandNotAllowed(
                    "shell metacharacters are not allowed; commands run without a shell",
                    details={"command": command},
                )
            try:
                argv = shlex.split(command)
            except ValueError as e:
                raise CommandNotAllowed(f"could not parse command: {e}", details={"command": command}) from e
        if not argv:
            raise CommandNotAllowed("empty command")
        return argv

    def check(self, argv: list[str]) -> CommandRule:
        binary = argv[0]
        if "/" in binary or "\\" in binary:
            raise CommandNotAllowed("binaries must be referenced by name, not path", details={"binary": binary})
        rule = self.rules.get(binary)
        if rule is None:
            raise CommandNotAllowed(
                f"command not in allowlist: {binary}", details={"binary": binary, "allowed": sorted(self.rules)}
            )
        if rule.allowed_subcommands is not None:
            sub = argv[1] if len(argv) > 1 else None
            if rule.allowed_subcommands == frozenset() and sub is not None:
                raise CommandNotAllowed(f"{binary} may not take arguments")
            if rule.allowed_subcommands and sub not in rule.allowed_subcommands:
                raise CommandNotAllowed(
                    f"subcommand not allowed: {binary} {sub}",
                    details={"allowed_subcommands": sorted(rule.allowed_subcommands)},
                )
        if not self.allow_network and rule.needs_network(argv):
            shown = " ".join(argv[:2])
            raise CommandNotAllowed(
                f"'{shown}' needs network access, which is disabled (allow_network_for_commands=false)",
                details={"binary": binary, "network": True},
            )
        for arg in argv[1:]:
            for denied in rule.denied_args:
                if arg == denied or arg.startswith(denied + "="):
                    raise CommandNotAllowed(f"argument not allowed for {binary}: {arg}")
                # Single-letter short flags: also catch clusters (-Bc) and attached values (-cCODE).
                if (
                    len(denied) == 2
                    and denied[0] == "-"
                    and arg.startswith("-")
                    and not arg.startswith("--")
                    and (arg.startswith(denied) or denied[1] in arg[1:].split("=")[0])
                ):
                    raise CommandNotAllowed(f"argument not allowed for {binary}: {arg}")
        return rule


def scrubbed_env(extra_path_dirs: list[str] | None = None) -> dict[str, str]:
    """Minimal environment for subprocesses: no inherited secrets."""
    keep = {"PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR", "USER", "SHELL"}
    env = {k: v for k, v in os.environ.items() if k in keep}
    if extra_path_dirs:
        env["PATH"] = os.pathsep.join([*extra_path_dirs, env.get("PATH", "")])
    env["AURA_SANDBOXED"] = "1"
    return env
