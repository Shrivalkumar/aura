"""Phase acceptance: a preference stored in one process lifetime is retrieved after re-opening the database."""

from __future__ import annotations

from pathlib import Path

from app.database.session import Database
from app.memory.base import MemoryIn, MemoryKind
from app.memory.episodic.recorder import extract_preferences
from app.memory.store import MemoryStore


async def test_preference_persists_across_database_reopen(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'memory.db'}"

    db1 = Database(url)
    await db1.create_all()
    store1 = MemoryStore(db1)
    [item] = extract_preferences("Remember that my preferred editor is VS Code.")
    saved = await store1.add(item)
    await store1.add(MemoryIn(kind=MemoryKind.PREFERENCE, content="User prefers dark mode", key="preference:theme"))
    superseded = await store1.add(
        MemoryIn(kind=MemoryKind.PREFERENCE, content="User prefers light mode", key="preference:theme")
    )
    await db1.dispose()

    db2 = Database(url)  # a brand-new engine/connection pool on the same file
    try:
        store2 = MemoryStore(db2)
        got = await store2.get(saved.id)
        assert got.content == "User's preferred editor is VS Code." and got.key == "preference:editor"
        active = {m.key: m.content for m in await store2.list(MemoryKind.PREFERENCE)}
        assert active == {"preference:editor": got.content, "preference:theme": "User prefers light mode"}
        ctx = await store2.retrieve_for_task("open the notes in my editor")
        assert ctx.preferences[0].memory.id == saved.id
        assert f"mem:{saved.id}" in ctx.to_prompt()
        assert superseded.id in {r.memory.id for r in ctx.preferences}
    finally:
        await db2.dispose()
