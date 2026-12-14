from __future__ import annotations

import pytest

from app.database.session import Database
from app.memory.base import MemoryKind
from app.memory.episodic.recorder import extract_preferences, record_task_outcome
from app.memory.store import MemoryStore


async def test_record_task_outcome(db: Database) -> None:
    store = MemoryStore(db)
    steps = [
        {"kind": "plan", "status": "succeeded"},
        {"kind": "action", "tool": "terminal_run", "status": "failed", "error": {"message": "python3: not found"}},
        {"kind": "action", "tool": "terminal_run", "status": "succeeded", "args": {"command": "python -m venv .venv"}},
        {"kind": "action", "tool": "fs_write", "status": "succeeded", "args": {"content": "password: hunter2"}},
    ]
    m = await record_task_outcome(
        store, "task123", "Create a venv with token sk-abcdefghijklmnopqrstuvwx", True, "venv created", steps, []
    )
    assert m.kind == MemoryKind.EPISODIC
    assert m.source == "task:task123" and m.source_task_id == "task123"
    assert "Task succeeded" in m.content and "terminal_run -> fs_write" in m.content
    assert "sk-abc" not in m.content and "REDACTED" in m.content  # objective secret redacted, not rejected
    assert "hunter2" not in str(m.data)  # args are never stored
    assert [s["tool"] for s in m.data["tool_sequence"]] == ["terminal_run", "terminal_run", "fs_write"]
    assert m.data["recoveries"][0]["tool"] == "terminal_run"
    assert m.data["recoveries"][0]["recovered_by"] == "terminal_run"
    assert m.data["success"] is True and "success" in m.tags
    hits = await store.search("create python venv", kind=MemoryKind.EPISODIC)
    assert hits[0].memory.id == m.id


async def test_record_failed_outcome(db: Database) -> None:
    store = MemoryStore(db)
    m = await record_task_outcome(
        store, "t2", "Build the C++ project", False, "", [{"tool": "run_build", "status": "failed"}], ["cmake missing"]
    )
    assert m.content.startswith("Task failed") and "cmake missing" in m.content
    assert m.data["unrecovered_failures"][0]["tool"] == "run_build"
    assert m.confidence < 1.0


@pytest.mark.parametrize(
    ("text", "key", "fragment"),
    [
        ("Remember that I prefer tabs over spaces.", "preference:indentation", "tabs over spaces"),
        ("My preferred editor is VS Code", "preference:editor", "VS Code"),
        ("my favourite browser is Firefox.", "preference:browser", "Firefox"),
        ("Always use pnpm for node projects", "preference:package manager for node projects", "pnpm"),
        ("I prefer pytest", "preference:test runner", "pytest"),
        ("From now on, write reports in British English.", "preference:write reports in british english", "British"),
        ("Create notes.md and remember that I prefer dark mode.", "preference:theme", "dark mode"),
        ("never commit directly to main", "preference:commit directly main", "never commit"),
    ],
)
def test_extract_preferences(text: str, key: str, fragment: str) -> None:
    items = extract_preferences(text)
    assert len(items) == 1
    assert items[0].kind == MemoryKind.PREFERENCE
    assert items[0].key == key
    assert fragment in items[0].content


@pytest.mark.parametrize(
    "text",
    [
        "Create a script that always prints hello",
        "Use Python for this script",
        "Open the downloads folder and list the files",
        "remember that my password is hunter2",
        "",
    ],
)
def test_extract_preferences_ignores_non_preferences(text: str) -> None:
    assert extract_preferences(text) == []


def test_extract_remember_fact_and_multiple() -> None:
    items = extract_preferences("Remember that the staging server is at 10.0.0.5. Also I prefer Firefox over Chrome.")
    kinds = {i.kind for i in items}
    assert kinds == {MemoryKind.SEMANTIC, MemoryKind.PREFERENCE}
    fact = next(i for i in items if i.kind == MemoryKind.SEMANTIC)
    assert fact.content == "The staging server is at 10.0.0.5."
    pref = next(i for i in items if i.kind == MemoryKind.PREFERENCE)
    assert pref.key == "preference:browser"


async def test_extracted_preferences_supersede(db: Database) -> None:
    store = MemoryStore(db)
    for text in ["My preferred editor is Vim", "My preferred editor is VS Code"]:
        for item in extract_preferences(text):
            await store.add(item)
    active = await store.list(MemoryKind.PREFERENCE)
    assert [m.content for m in active] == ["User's preferred editor is VS Code."]
