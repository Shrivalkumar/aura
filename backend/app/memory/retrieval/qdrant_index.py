"""Optional Qdrant vector index.

Used only when ``qdrant-client`` is importable AND a URL is configured. SQLite
remains the source of truth; Qdrant only accelerates vector search. Every
Qdrant failure is reported to the caller, which falls back to numpy/lexical.
"""

from __future__ import annotations

import importlib
import uuid
from typing import Any

from app.observability.logging import get_logger

log = get_logger(__name__)


def qdrant_available() -> bool:
    try:
        importlib.import_module("qdrant_client")
    except ImportError:
        return False
    return True


def _point_id(memory_id: str) -> str:
    """Qdrant ids must be UUIDs or ints; memory ids are uuid4 hex (or arbitrary strings)."""
    try:
        return str(uuid.UUID(hex=memory_id))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"aura-memory:{memory_id}"))


class QdrantIndex:
    """Thin async wrapper. ``client`` may be injected (tests use a mock)."""

    def __init__(self, client: Any, collection: str = "aura_memories") -> None:
        self.client = client
        self.collection = collection
        self._dim: int | None = None

    @classmethod
    def create(
        cls, url: str | None, collection: str = "aura_memories", api_key: str | None = None
    ) -> QdrantIndex | None:
        """Return an index, or ``None`` when qdrant-client is missing or no URL is given."""
        if not url or not qdrant_available():
            return None
        mod = importlib.import_module("qdrant_client")
        client = mod.AsyncQdrantClient(url=url, api_key=api_key)
        return cls(client, collection)

    async def _ensure_collection(self, dim: int) -> None:
        if self._dim == dim:
            return
        exists = await self.client.collection_exists(self.collection)
        if not exists:
            models = importlib.import_module("qdrant_client.models")
            await self.client.create_collection(
                collection_name=self.collection,
                vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE),
            )
        self._dim = dim

    async def upsert(self, memory_id: str, vector: list[float], payload: dict[str, Any]) -> None:
        await self._ensure_collection(len(vector))
        point = {"id": _point_id(memory_id), "vector": list(vector), "payload": {**payload, "memory_id": memory_id}}
        try:
            models = importlib.import_module("qdrant_client.models")
            points: list[Any] = [models.PointStruct(**point)]
        except ImportError:  # mocked client in tests
            points = [point]
        await self.client.upsert(collection_name=self.collection, points=points)

    async def search(
        self, vector: list[float], *, limit: int, kind: str | None = None, embedding_model: str | None = None
    ) -> list[tuple[str, float]]:
        must: list[dict[str, Any]] = []
        if kind:
            must.append({"key": "kind", "match": {"value": kind}})
        if embedding_model:
            must.append({"key": "embedding_model", "match": {"value": embedding_model}})
        query_filter: Any = {"must": must} if must else None
        if query_filter is not None:
            try:
                models = importlib.import_module("qdrant_client.models")
                query_filter = models.Filter(**query_filter)
            except ImportError:
                pass
        resp = await self.client.query_points(
            collection_name=self.collection,
            query=list(vector),
            limit=limit,
            query_filter=query_filter,
            with_payload=True,
        )
        points = getattr(resp, "points", resp)
        out: list[tuple[str, float]] = []
        for p in points:
            payload = getattr(p, "payload", None) or {}
            mid = payload.get("memory_id")
            if mid:
                out.append((str(mid), float(getattr(p, "score", 0.0))))
        return out

    async def delete(self, memory_id: str) -> None:
        try:
            models = importlib.import_module("qdrant_client.models")
            selector: Any = models.PointIdsList(points=[_point_id(memory_id)])
        except ImportError:
            selector = [_point_id(memory_id)]
        await self.client.delete(collection_name=self.collection, points_selector=selector)
