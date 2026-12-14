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
- **Desktop control** on Linux (`xdotool`) operates the real display. Use it only inside the sandbox's virtual X display. On macOS see "Host desktop control" below.

## Host desktop control (macOS)
The macOS backend (`backend/app/computer/desktop/macos.py`, tools in `backend/app/tools/desktop/`) drives the user's **real** Mac with Quartz CGEvents. It is built to fail closed.

**Opt-in and honesty.**
- Input (click, type, keys, scroll, drag, open app) is only advertised when **all** of these hold: the `macos` extra is installed, macOS reports the process as Accessibility-trusted (`AXIsProcessTrusted`), and the operator set `AURA_DESKTOP_HOST_CONTROL=true` (or `AURA_SANDBOXED=true`). Otherwise the capability is missing and the session raises `ComputerCapabilityUnsupported` with the exact fix (which app to grant, where in System Settings, or the opt-in).
- Screenshots need Screen Recording (`CGPreflightScreenCaptureAccess`). The accessibility element tree needs Accessibility. Observation works without the opt-in.
- Permissions are re-probed on every status call and before refusing an action, so a newly granted permission is picked up. A missing one is never faked.

**Escalation (only ever adds SENSITIVE, which always needs a human).** The baseline for input is EXECUTE, which the default config auto-approves.
- *Always, sandboxed or not:*
  - the target's accessibility label looks outward-facing or destructive. This uses the browser vocabulary plus desktop words such as sign in, allow, trash, quit, shut down, lock screen, install, share and don't save. A generic OK/Yes/Continue/Save inside a dialog or sheet also counts;
  - typing into a secure (password) field, text containing a newline, or `submit=true`;
  - key chords that press Return/Enter, quit (cmd+q), close (cmd+w), delete (cmd+delete, cmd+shift+delete), force quit (cmd+option+esc), lock (ctrl+cmd+q), log out (cmd+shift+q) or open Spotlight (cmd+space);
  - opening a protected app, or any app not on `AURA_DESKTOP_APP_ALLOWLIST`.
- *Additionally on a non-sandboxed host:*
  - **any** input while the frontmost app is terminal/shell-capable, scripting, an IDE with a terminal, or security-critical. That covers Terminal, iTerm2, Warp, Ghostty, kitty, Alacritty, WezTerm, Hyper, Tabby, Script Editor, Automator, Shortcuts, VS Code, Cursor, Windsurf, Zed, Xcode, JetBrains IDEs, System Settings, Keychain Access, Passwords, 1Password, Bitwarden, SecurityAgent and Touch ID prompts, Activity Monitor, Installer and Disk Utility. Typing into a terminal is arbitrary shell, so it can never bypass `CommandPolicy` silently;
  - any input while the frontmost app cannot be determined;
  - any input while the AURA dashboard itself is the focused window, so the agent can never approve its own requests;
  - a click or drag at raw coordinates where neither a live accessibility hit-test nor the last observation identifies an element, a ref that isn't in the last observation, or typing when the focused element can't be identified;
  - a hit-tested element owned by a protected app, such as an auth dialog floating over a browser;
  - delete keys and any drag while Finder is frontmost.
- **Time of check vs. time of use.** `permissions_for` records its reasons. `run()` re-assesses immediately before acting and **refuses** (`PermissionDenied`) if any new reason appeared, for example when a terminal came to the front while an approval was pending. An input tool that was never assessed by the policy engine refuses anything sensitive.

**Failsafe corner.** Before every input action, and between chunks of long typing, scrolling and dragging, the session reads the pointer position. If the pointer is within 3 pt of the top-left corner (0,0), the action is aborted and the kill switch is engaged with the reason "macOS failsafe corner". Every later action is denied until the user releases the stop in the dashboard. AURA itself refuses to move the pointer into that corner.

**Screen content is untrusted.** App names, window titles, element labels and visible text reach the model only inside `wrap_untrusted()` blocks. They are also scanned by the injection heuristics, which raise the approval bar. Secure-field values are never read.

**Residual risks (honest limits).**
- Label-based classification is heuristic. An unlabeled icon button that sends, pays or deletes is only caught if it is unidentifiable (fail safe) or sits in a protected app. Apps that misreport accessibility labels can defeat it.
- The protected-app list is finite. Shell-capable apps not on it, such as a little-known terminal emulator or an app with an embedded console, get the baseline EXECUTE treatment, apart from Return and the label rules.
- With host control on, input can do anything the logged-in user can do through the GUI, including saving files outside the workspace (PathGuard doesn't apply to GUI apps) and sending data through apps. Keep `AURA_DESKTOP_HOST_CONTROL` off unless you're watching, or use `AURA_AUTO_APPROVE_LEVELS='["READ"]'` to approve every input by hand.
- The frontmost app is re-checked right before acting, but there is still a window of milliseconds between that check and the event being delivered.
- Only the main display is captured and addressed.
- Linux X11 input is not gated by `AURA_DESKTOP_HOST_CONTROL`. It is intended for the sandbox's virtual display.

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
