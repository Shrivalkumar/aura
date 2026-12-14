"""Embedding abstraction.

Memory never talks to an LLM provider directly. The runtime injects an
``Embedder`` (an adapter over the LLM router). Memory must work without one
(lexical mode) and must survive an embedder that raises.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

import numpy as np
import numpy.typing as npt


@runtime_checkable
class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> tuple[list[list[float]], str]:
        """Return one vector per input text and the embedding model id.

        Embedders MAY also accept a keyword ``input_type`` ("query" | "document");
        MemoryStore passes it only when the embedder's signature supports it.
        """
        ...


def pack_vector(vector: list[float] | npt.NDArray[np.floating]) -> bytes:
    """Serialize a vector as little-endian float32 bytes (MemoryRow.embedding)."""
    return np.asarray(vector, dtype="<f4").tobytes()


def unpack_vector(blob: bytes) -> npt.NDArray[np.float32]:
    return np.frombuffer(blob, dtype="<f4").astype(np.float32)
