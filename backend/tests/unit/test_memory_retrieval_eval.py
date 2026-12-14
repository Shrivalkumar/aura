"""Small retrieval-accuracy eval: lexical vs hybrid on a fixed corpus."""

from __future__ import annotations

import pytest

from app.database.session import Database
from app.memory.base import MemoryIn, MemoryKind
from app.memory.store import MemoryStore
from tests.unit.test_memory_store import HashEmbedder

CORPUS: dict[str, tuple[MemoryKind, str, str | None]] = {
    "editor": (MemoryKind.PREFERENCE, "User's preferred code editor is VS Code", "preference:editor"),
    "indent": (MemoryKind.PREFERENCE, "User prefers 4 spaces for indentation, never tabs", "preference:indentation"),
    "browser": (MemoryKind.PREFERENCE, "User browses the web with Firefox", "preference:browser"),
    "reports": (MemoryKind.SEMANTIC, "Weekly status reports are saved as Markdown in docs/reports", None),
    "tests": (MemoryKind.SEMANTIC, "The backend test suite runs with pytest from the backend directory", None),
    "deploy": (MemoryKind.SEMANTIC, "Production deploys happen through the GitHub Actions release workflow", None),
    "db": (MemoryKind.SEMANTIC, "The local database is SQLite stored at data/aura.db", None),
    "cpp": (
        MemoryKind.EPISODIC,
        "Task succeeded: set up C++ project with CMake. Workflow: fs_write -> run_build",
        None,
    ),
    "venv": (MemoryKind.EPISODIC, "Task failed: create Python virtual environment; python3 missing from PATH", None),
    "invoice": (MemoryKind.EPISODIC, "Task succeeded: organized invoices folder by file extension", None),
    "lang": (MemoryKind.PREFERENCE, "User writes documentation in British English", "preference:language"),
    "music": (MemoryKind.SEMANTIC, "User listens to jazz while working", None),
}

QUERIES: list[tuple[str, str]] = [
    ("open the project in my editor", "editor"),
    ("what indentation should I use", "indent"),
    ("which browser to open the website in", "browser"),
    ("write the weekly status report", "reports"),
    ("run the backend tests", "tests"),
    ("how do we deploy to production", "deploy"),
    ("where is the sqlite database", "db"),
    ("scaffold a new cmake c++ project", "cpp"),
    ("create a python virtual environment", "venv"),
    ("sort my invoices by extension", "invoice"),
    ("spelling for documentation", "lang"),
]


async def _accuracy(db: Database, store: MemoryStore) -> float:
    ids: dict[str, str] = {}
    for name, (kind, content, key) in CORPUS.items():
        ids[name] = (await store.add(MemoryIn(kind=kind, content=content, key=key))).id
    correct = 0
    for query, expected in QUERIES:
        hits = await store.search(query, limit=3)
        if hits and hits[0].memory.id == ids[expected]:
            correct += 1
    return correct / len(QUERIES)


@pytest.mark.parametrize("mode", ["lexical", "hybrid"])
async def test_retrieval_top1_accuracy(db: Database, mode: str) -> None:
    store = MemoryStore(db, embedder=HashEmbedder() if mode == "hybrid" else None)
    acc = await _accuracy(db, store)
    print(f"\n[memory-eval] mode={mode} top1_accuracy={acc:.2f} ({len(QUERIES)} queries, {len(CORPUS)} memories)")
    assert acc >= 0.8
