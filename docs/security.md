# AURA Security Model

AURA acts on a computer, so its biggest risk is unsafe execution: destructive commands, exfiltration, unwanted purchases and messages, and manipulation through prompt injection. The design rests on one rule: **the model proposes, the executor disposes.** No model output ever executes without passing the `ActionExecutor` (`backend/app/agent/runtime/executor.py`).

## Threat model (summary)

| Threat | Vector | Mitigation |
|---|---|---|
| Destructive or arbitrary command execution | Model asks to run `rm -rf`, `curl \| sh` | No shell. Commands are parsed to argv, binaries are allowlisted by name with per-binary sub-command and arg restrictions, and metacharacters are rejected. Binaries that execute arbitrary code (python, node, make, npm run, …) require **approval unless `AURA_SANDBOXED=true`**. |
| Filesystem escape | `../`, absolute paths, symlinks, `~/.ssh` | `PathGuard` resolves symlinks before the containment check, and protected names are always denied. Command path arguments are checked too. |
| Secret exfiltration | Reading env vars, credential files; logging keys | Subprocesses get a scrubbed env. Keys are `SecretStr`. All logs go through `redact_processor` plus registered-secret masking. Credential paths are denied. The provider status endpoint never returns keys. |
| Prompt injection | Web pages, files, tool output containing instructions | External content is wrapped in random-tagged `<untrusted_content>` blocks the content cannot close. The system prompt denies them authority. Heuristic detection raises the approval bar: for 3 steps after a hit, any non-READ action needs approval. Permissions are enforced structurally regardless of what the model is convinced of. |
| Unwanted outward actions | Submitting forms, buying, sending, deleting | `SENSITIVE` permission, which can **never** be auto-approved (`NEVER_AUTO_APPROVE`, enforced in config parsing and in `PolicyEngine`). Browser clicks and typing escalate per call when the target looks like submit/buy/send/delete. `fs_delete` is SENSITIVE and moves files to trash. |
| Runaway agent | Infinite loops, retry storms | Step, replan and retry budgets, task timeout, blocking of identical failing actions, and a **kill switch** (`POST /api/safety/emergency-stop`) that cancels running tasks and makes the executor deny everything until released. |
| Approval spoofing | Model claims "user approved" | Approvals exist only as DB rows decided through the API. Expired or denied requests count as rejection. Orphaned approvals are expired on restart. |
| Unauthorized API access | Another local process or network user | Binds to 127.0.0.1 by default. Optional bearer token `AURA_API_TOKEN`, compared in constant time and also required by the WebSocket. CORS is restricted. |
| Malicious MCP servers | Tools with bad schemas or outputs | MCP tools are EXTERNAL and need approval unless explicitly trusted per tool. Schemas are validated and outputs wrapped as untrusted. |
| Rate-limit evasion / ToS | Key rotation | Not implemented by design. Bounded backoff and fallback to *other providers* only. |

## Permission levels

| Level | Meaning | Auto-approved by default |
|---|---|---|
| READ | Read-only operations | yes |
| WRITE | Create or modify files inside the workspace | yes |
| EXECUTE | Allowlisted commands | yes (but arbitrary-code binaries escalate to SENSITIVE outside the sandbox) |
| EXTERNAL | Web and external services | no; granted per task when the user picks the `browser` environment |
| SENSITIVE | Irreversible or outward-facing | **never** |

Configure with `AURA_AUTO_APPROVE_LEVELS='["READ"]'` for maximum caution.

## Audit trail
Every action produces these audit events: `action.requested`, `policy.decision` (with permissions and reasons), `approval.requested`, `approval.approved|denied|expired`, and `action.result` (with verification). Plus `safety.emergency_stop` and `safety.released`. Audit write failures raise errors (fail closed) and are never swallowed.

## Sandboxing: honest limits
- **Bare host (development):** PathGuard and CommandPolicy are *application-level* controls. They significantly reduce risk, but they are not a security boundary against a determined adversary. For example, an approved `python3 script.py` can do anything the AURA user can do. That is why such commands require approval on a bare host.
- **Container (`deployment/sandbox`):** runs as an unprivileged user with dropped capabilities, read-only root filesystem, CPU and memory limits, a mounted workspace only, no host credentials, and an isolated browser profile. `AURA_SANDBOXED=true` lets arbitrary-code commands run without approval *inside* the container. Containers share the host kernel, so a kernel exploit escapes them.
- **VM (recommended for untrusted workloads):** run the sandbox image inside a dedicated VM, for example a Lima or UTM Linux VM on macOS or Firecracker on Linux, so a container escape still lands in a disposable guest.
- **Network:** commands get no network-specific isolation on a bare host. In Compose, the agent container can be attached to an egress-restricted network (see `deployment/`).
- **Desktop control** on the host (`xdotool`) operates the real display. Use it only inside the sandbox's virtual X display.

## Command, git, MCP and memory hardening (2026-12-14 review)
- **Argv path checks cover short-option clusters (SEC-1, critical, fixed).** `sort -uo/outside/file` and `sort -mo.git/config` used to bypass the workspace and `.git` checks, because only `arg[2:]` was examined. Every suffix of a short-option cluster is now checked. Regression tests: `tests/security/test_review_argv.py`.
- **Network rules are enforced in `CommandPolicy.check()`.** Rules declare `network=True` or `network_subcommands` (`pip install`, `npm install`, `git clone/fetch/pull/push`, …). With `allow_network_for_commands=false`, these are refused. Networked calls also add the EXTERNAL permission.
- **Git refuses repos with config that can run programs.** Before every git call, the repo-local and worktree config (with includes followed) is scanned. Git is refused if any filter, diff textconv or command, fsmonitor, pager, editor, sshCommand, askPass, hooksPath, `!` alias, include, or submodule `update=!` is present. On top of that, every invocation forces safe values via `GIT_CONFIG_*` environment overrides, which take precedence over repo config. Hooks are disabled.
- **MCP:** all result and error text from MCP servers is wrapped with `wrap_untrusted()` and size-bounded, with truncation inside the wrapper. Server annotations can only *raise* permissions: `destructiveHint` means SENSITIVE. Missing annotations or `readOnlyHint` never waive approval. Every MCP tool needs approval unless the operator lists it in `trusted_tools`. MCP is off unless `AURA_MCP_ENABLED=true`.
- **Memory and skills in prompts:** working-memory sections derived from tool output (observations, step results, app state) are wrapped as untrusted. Retrieved episodic and semantic memories, and skill planning hints, are wrapped too.
- **Builtin skills are not trusted on install.** They start `proposed` and become `validated` only after their validation procedure actually runs and passes.

## Residual risks
- The git config scan happens immediately before git runs. A process *outside* AURA that edits `.git/config` in between could race it. AURA's own tools cannot write inside `.git`.
- `cargo` and `go` builds may download dependencies. They're marked arbitrary-code (approval needed outside the sandbox) but not "network".
1. Injection detection is heuristic. A sufficiently subtle injection can still steer the model into *permitted* (non-sensitive) actions, such as writing junk files in the workspace or navigating to sites.
2. SENSITIVE classification of browser clicks is heuristic. An unlabeled icon button that submits a payment may not be recognized. Mitigation: keep EXTERNAL off for untrusted sites and use domain allowlists (`AURA_BROWSER_ALLOWED_DOMAINS`).
3. Allowlisted build tools (make, cmake, npm) execute project-defined code by nature.
4. The free-tier LLM providers' terms may allow training on prompts. Do not send confidential data (see `docs/model-providers.md`).

## Reporting
Security issues: open a private advisory on the repository. Don't file public issues.
