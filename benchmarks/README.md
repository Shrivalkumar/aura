# AURA internal benchmark

`tasks.yaml` holds 20 repeatable tasks across filesystem, reporting, development, browser and safety. Browser tasks use a local fixture site (`backend/tests/e2e/site`), so runs are reproducible and need no internet access.

## Principles
- **Success = deterministic checks of the final state.** The agent's own claim is recorded separately. `false_success` is a task the agent called completed while the checks fail. That is the worst failure mode, and it is tracked explicitly.
- **Approvals are a human checkpoint.** By default the harness **denies** every approval request. The `--auto-approve` flag is an explicit operator opt-in that approves only the tools listed in each task's `approve:` field. Every auto-approval is recorded as a human intervention.
- **No invented numbers.** Results come only from recorded runs. Cost is `null` for free tiers.
- Each task runs in a fresh workspace and a fresh database.

## Run
```bash
backend/.venv/bin/python benchmarks/run.py                          # all tasks (approvals denied)
backend/.venv/bin/python benchmarks/run.py --auto-approve           # opt-in: allow listed tools
backend/.venv/bin/python benchmarks/run.py --category browser --repeat 3
backend/.venv/bin/python benchmarks/run.py --only fs-01-create-file
```
Results go to `results/<UTC timestamp>.json`: the summary, the environment, models used, per-task check results, and a step trace.

Metrics: task completion rate, false-success rate, action success rate, recoveries, average duration, human intervention rate, LLM calls and failures (including rate limits), and per-category completion.

## Compatibility
This is an internal benchmark. It does **not** implement the OSWorld or WebArena task formats or their evaluators, and makes no compatibility claims.

## Published results
None yet. Runs on free-tier models vary with provider load and rate limits. Report results with the JSON file and the date.
