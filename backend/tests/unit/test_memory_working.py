from __future__ import annotations

import json

from app.memory.working import WorkingMemory


def test_bounded_and_snapshot_restore_roundtrip() -> None:
    wm = WorkingMemory(goal="Build the report", plan_summary="1. gather 2. write", max_observations=3, max_steps=5)
    for i in range(10):
        wm.add_observation(f"obs {i}")
        wm.add_step(f"step {i}")
    wm.add_note("remember the deadline")
    wm.add_note("remember the deadline")  # deduplicated
    wm.set_app_state("browser", {"url": "https://example.com", "tabs": 2})
    wm.set_pending(["fs_write report.md"])
    wm.current_subtask = "write"
    assert list(wm.recent_observations) == ["obs 7", "obs 8", "obs 9"]
    assert wm.step_history == [f"step {i}" for i in range(5, 10)]
    assert wm.dropped_steps == 5
    assert wm.notes == ["remember the deadline"]

    snap = wm.snapshot()
    json.dumps(snap)  # JSON-serializable
    restored = WorkingMemory.restore(json.loads(json.dumps(snap)))
    assert restored.snapshot() == snap
    assert restored.recent_observations.maxlen == 3
    restored.add_observation("obs 10")
    assert list(restored.recent_observations) == ["obs 8", "obs 9", "obs 10"]


def test_snapshot_handles_non_json_app_state() -> None:
    wm = WorkingMemory(goal="g")
    wm.set_app_state("obj", object())
    snap = wm.snapshot()
    assert isinstance(snap["app_state"]["obj"], str)


def test_to_prompt_respects_budget_and_priority() -> None:
    wm = WorkingMemory(goal="Organize downloads", plan_summary="list, group, move", current_subtask="group files")
    for i in range(30):
        wm.add_step("x" * 200 + str(i))
        wm.add_observation("y" * 300)
    text = wm.to_prompt(max_chars=600)
    assert len(text) <= 600
    assert text.startswith("Goal: Organize downloads")
    assert "Current subtask: group files" in text
    full = wm.to_prompt(max_chars=20_000)
    assert "earlier steps omitted" in full
    assert WorkingMemory().to_prompt() == ""


def test_long_items_are_clipped() -> None:
    wm = WorkingMemory(max_item_chars=50)
    wm.add_observation("z" * 500)
    assert len(wm.recent_observations[0]) == 50
