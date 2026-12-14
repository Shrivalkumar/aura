from app.memory.base import MemoryIn, MemoryKind
from app.memory.store import MemoryStore


class RecordingEmbedder:
    def __init__(self) -> None:
        self.calls: list[str | None] = []

    async def embed(self, texts, *, input_type=None):
        self.calls.append(input_type)
        return [[1.0, 0.0, 0.5] for _ in texts], "test-embed"


class LegacyEmbedder:
    async def embed(self, texts):
        return [[1.0, 0.0, 0.5] for _ in texts], "legacy"


async def test_writes_embed_as_document_and_searches_as_query(db):
    emb = RecordingEmbedder()
    store = MemoryStore(db, emb)
    await store.add(MemoryIn(kind=MemoryKind("semantic"), content="The user prefers short reports"))
    await store.search("short reports")
    assert emb.calls == ["document", "query"]


async def test_legacy_embedders_without_input_type_still_work(db):
    store = MemoryStore(db, LegacyEmbedder())
    await store.add(MemoryIn(kind=MemoryKind("semantic"), content="likes tea"))
    results = await store.search("tea")
    assert len(results) == 1
