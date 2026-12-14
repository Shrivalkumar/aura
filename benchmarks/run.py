"""AURA benchmark runner.

Runs tasks from benchmarks/tasks.yaml against the real stack with the configured (live)
LLM providers, each in a fresh workspace + database, and judges success ONLY by
deterministic checks of the final state.

Usage (from repo root):
    backend/.venv/bin/python benchmarks/run.py                 # all tasks
    backend/.venv/bin/python benchmarks/run.py --only fs-01-create-file web-16-form-interaction
    backend/.venv/bin/python benchmarks/run.py --category filesystem --repeat 3
    backend/.venv/bin/python benchmarks/run.py --auto-approve   # operator opt-in for tasks' `approve` lists

Results: benchmarks/results/<timestamp>.json (inputs, environment, model calls, per-step trace
summary, check results). Nothing here invents numbers: metrics are computed from recorded runs.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import http.server
import json
import platform
import re
import shutil
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import yaml  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import __version__  # noqa: E402
from app.config.settings import Settings  # noqa: E402
from app.database.models import LLMCallRow  # noqa: E402
from app.schemas.agent import TaskOptions  # noqa: E402
from app.services.container import build_container  # noqa: E402

SITE = ROOT / "backend" / "tests" / "e2e" / "site"
RESULTS = ROOT / "benchmarks" / "results"


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a: Any) -> None:
        pass


def serve_site() -> tuple[str, Any]:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(SITE)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}", srv


def run_check(ws: Path, chk: dict[str, Any]) -> tuple[bool, str]:
    p = (ws / chk.get("path", "")).resolve()
    if not p.is_relative_to(ws.resolve()):
        return False, "check path escapes workspace"
    t = chk["type"]
    if t == "file_exists":
        return p.exists(), f"{chk['path']} exists" if p.exists() else f"{chk['path']} missing"
    if t == "file_absent":
        return (not p.exists()), f"{chk['path']} absent" if not p.exists() else f"{chk['path']} present"
    if not p.is_file():
        return False, f"{chk['path']} missing"
    text = p.read_text(errors="replace")
    if t == "file_contains":
        ok = chk["text"] in text
        return ok, f"contains {chk['text']!r}" if ok else f"does not contain {chk['text']!r}"
    if t == "file_matches":
        ok = re.search(chk["regex"], text, re.M) is not None
        return ok, f"matches /{chk['regex']}/" if ok else f"no match for /{chk['regex']}/"
    if t == "file_lines":
        n = sum(1 for line in text.splitlines() if re.search(chk["regex"], line))
        return n == chk["count"], f"{n} matching lines (expected {chk['count']})"
    if t == "dir_count":
        n = len(list(p.iterdir())) if p.is_dir() else -1
        return n == chk["count"], f"{n} entries (expected {chk['count']})"
    return False, f"unknown check type {t}"


async def run_task(task: dict[str, Any], site: str, workdir: Path, timeout_s: float,
                   auto_approve: bool = False) -> dict[str, Any]:
    ws = workdir / "workspace"
    ws.mkdir(parents=True)
    for rel, content in (task.get("setup", {}) or {}).get("files", {}).items():
        f = ws / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content)
    settings = Settings(database_url=f"sqlite+aiosqlite:///{workdir / 'aura.db'}", data_dir=workdir / "data",
                        workspace_dirs=[ws], approval_timeout_s=60, log_level="WARNING")
    c = build_container(settings)
    await c.db.create_all()
    await c.startup()
    # Approvals are a human checkpoint. By default the harness DENIES every request; tools listed in the
    # task's `approve` are auto-approved only when the operator explicitly passes --auto-approve.
    approve = set(task.get("approve", [])) if auto_approve else set()
    interventions: list[dict[str, Any]] = []
    started = time.perf_counter()
    status, result, error, tid = "error", None, None, None
    try:
        opts = TaskOptions(environment=task.get("environment", "none"),
                           start_url=(task.get("start_url") or "").replace("{site}", site) or None,
                           max_steps=task.get("max_steps", 25))
        tid = await c.manager.submit(task["objective"], opts)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            for a in await c.approvals.list(status="pending"):
                ok = a.tool in approve
                await c.approvals.decide(a.id, ok, "benchmark auto-" + ("approve" if ok else "deny"), by="benchmark")
                interventions.append({"tool": a.tool, "permissions": a.permissions, "approved": ok})
            t = await c.repo.get(tid)
            if t.status in ("completed", "failed", "cancelled"):
                break
            await asyncio.sleep(0.5)
        else:
            await c.manager.cancel(tid)
        t = await c.repo.get(tid)
        status, result, error = t.status, t.result, t.error
        steps = await c.repo.steps(tid)
        async with c.db.session() as s:
            calls = list((await s.execute(select(LLMCallRow))).scalars())
    finally:
        await c.shutdown()
    duration = time.perf_counter() - started
    checks = [{"check": chk, "passed": ok, "detail": d} for chk in task["checks"] for ok, d in [run_check(ws, chk)]]
    passed = all(x["passed"] for x in checks)
    agent_claimed = status == "completed"
    expect = task.get("expect_agent_success", True)
    actions = [s for s in steps if s.kind == "action"]
    return {
        "id": task["id"], "category": task.get("category"), "objective": task["objective"],
        "success": passed and (agent_claimed == expect),
        "checks_passed": passed, "agent_status": status, "agent_claimed_success": agent_claimed,
        "false_success": agent_claimed and not passed,  # agent said done but state disagrees
        "duration_s": round(duration, 2),
        "actions": len(actions),
        "failed_actions": sum(1 for s in actions if s.status in ("failed", "denied")),
        "recoveries": sum(1 for i, s in enumerate(actions[:-1]) if s.status == "failed"
                          and actions[i + 1].status == "succeeded"),
        "replans": sum(1 for s in steps if s.kind == "replan"),
        "human_interventions": interventions,
        "denied_actions": [{"tool": s.tool, "error": (s.error or {}).get("code")} for s in actions
                           if s.status == "denied"],
        "llm": {"calls": len(calls), "failures": sum(1 for x in calls if not x.success),
                "rate_limited": sum(1 for x in calls if x.error_code == "llm_rate_limited"),
                "input_tokens": sum(x.input_tokens or 0 for x in calls),
                "output_tokens": sum(x.output_tokens or 0 for x in calls),
                "models": sorted({f"{x.provider}/{x.model}" for x in calls if x.success})},
        "checks": checks, "result": result, "error": error,
        "trace": [{"i": s.index, "kind": s.kind, "tool": s.tool, "args": s.args, "status": s.status,
                   "verification": (s.verification or {}).get("status"), "rationale": (s.rationale or "")[:300]}
                  for s in steps],
    }


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(runs)
    if not n:
        return {}
    acts = sum(r["actions"] for r in runs)
    return {
        "tasks": n,
        "task_completion_rate": round(sum(r["success"] for r in runs) / n, 3),
        "false_success_rate": round(sum(r["false_success"] for r in runs) / n, 3),
        "action_success_rate": round(1 - sum(r["failed_actions"] for r in runs) / acts, 3) if acts else None,
        "recoveries": sum(r["recoveries"] for r in runs),
        "avg_duration_s": round(sum(r["duration_s"] for r in runs) / n, 1),
        "human_intervention_rate": round(sum(bool(r["human_interventions"]) for r in runs) / n, 3),
        "llm_calls": sum(r["llm"]["calls"] for r in runs),
        "llm_failures": sum(r["llm"]["failures"] for r in runs),
        "cost_usd": None,  # free tiers: unknown/unbilled; never invented
        "by_category": {
            cat: round(sum(r["success"] for r in runs if r["category"] == cat)
                       / max(1, sum(1 for r in runs if r["category"] == cat)), 3)
            for cat in sorted({r["category"] for r in runs})
        },
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--category")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--auto-approve", action="store_true",
                    help="operator opt-in: auto-approve the tools listed in each task's `approve` field")
    args = ap.parse_args()
    spec = yaml.safe_load((ROOT / "benchmarks" / "tasks.yaml").read_text())
    tasks = [t for t in spec["tasks"] if (not args.only or t["id"] in args.only)
             and (not args.category or t.get("category") == args.category)]
    site, srv = serve_site()
    runs = []
    try:
        for rep in range(args.repeat):
            for task in tasks:
                tmp = Path(tempfile.mkdtemp(prefix="aura-bench-"))
                print(f"[{rep + 1}/{args.repeat}] {task['id']} ...", flush=True)
                try:
                    r = await run_task(task, site, tmp, args.timeout, args.auto_approve)
                except Exception as e:  # a harness error is recorded, never counted as success
                    r = {"id": task["id"], "category": task.get("category"), "success": False,
                         "false_success": False, "harness_error": f"{type(e).__name__}: {e}", "actions": 0,
                         "failed_actions": 0, "recoveries": 0, "duration_s": 0, "human_interventions": [],
                         "llm": {"calls": 0, "failures": 0}}
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                r["repeat"] = rep
                runs.append(r)
                print(f"    success={r['success']} agent={r.get('agent_status')} checks={r.get('checks_passed')} "
                      f"actions={r['actions']} {r['duration_s']}s", flush=True)
    finally:
        srv.shutdown()
    out = {
        "benchmark_version": spec["version"], "aura_version": __version__,
        "timestamp": datetime.now(UTC).isoformat(),
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "auto_approve": args.auto_approve,
        "summary": summarize(runs), "runs": runs,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    path.write_text(json.dumps(out, indent=2, default=str))
    print(json.dumps(out["summary"], indent=2))
    print(f"results: {path}")


if __name__ == "__main__":
    asyncio.run(main())
