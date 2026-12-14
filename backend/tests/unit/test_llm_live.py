"""Live smoke test against a real provider. Skipped unless GEMINI_API_KEY or GROQ_API_KEY is set."""

from __future__ import annotations

import os

import pytest

from app.config.settings import Settings
from app.llm.base import GenerationParams, Message, Purpose
from app.llm.registry import build_provider_registry
from app.llm.router import LLMRouter

pytestmark = pytest.mark.live_llm


@pytest.mark.skipif(
    not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GROQ_API_KEY")),
    reason="needs GEMINI_API_KEY or GROQ_API_KEY",
)
async def test_live_tiny_generate() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    registry = build_provider_registry(settings)
    router = LLMRouter(registry, registry.catalog, max_retries=1)
    try:
        resp = await router.generate(
            Purpose.GENERAL,
            [Message(role="user", content="Reply with the single word: OK")],
            params=GenerationParams(max_tokens=256, temperature=0),
        )
        assert resp.provider in ("gemini", "groq", "openrouter", "cerebras", "mistral", "cohere", "ollama")
        assert resp.text.strip() or resp.finish_reason
    finally:
        await registry.aclose()
