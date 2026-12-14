"""Memory contract shared by the memory engine, the runtime and the API."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class MemoryKind(StrEnum):
    EPISODIC = "episodic"  # what happened in past tasks (outcomes, workflows, recoveries)
    SEMANTIC = "semantic"  # stable facts / application knowledge / reusable instructions
    PREFERENCE = "preference"  # user preferences (keyed; newer value supersedes older)


class MemoryIn(BaseModel):
    kind: MemoryKind
    content: str = Field(min_length=1, max_length=8000)
    key: str | None = Field(default=None, max_length=256)
    data: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    source: str = "user"
    source_task_id: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class MemoryOut(BaseModel):
    id: str
    kind: MemoryKind
    content: str
    key: str | None
    data: dict[str, Any]
    tags: list[str]
    source: str
    source_task_id: str | None
    confidence: float
    superseded_by: str | None
    created_at: datetime
    updated_at: datetime
    access_count: int


class RetrievedMemory(BaseModel):
    memory: MemoryOut
    score: float
    method: str  # "vector" | "lexical" | "key"
