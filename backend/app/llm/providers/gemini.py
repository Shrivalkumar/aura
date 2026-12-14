"""Google Gemini (AI Studio) via its OpenAI-compatible endpoint (beta).

Embeddings use the compat ``/embeddings`` route. Reasoning cannot be disabled on
Gemini 3/4 models, so budget ``max_tokens`` generously.
"""

from __future__ import annotations

from pydantic import SecretStr

from app.llm.base import ModelInfo
from app.llm.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
ENV_VAR = "GEMINI_API_KEY"


class GeminiProvider(OpenAICompatibleProvider):
    def __init__(
        self,
        api_key: SecretStr | None,
        models: list[ModelInfo],
        *,
        base_url: str | None = None,
        timeout: float = 90.0,
        health_path: str | None = "/models",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            "gemini", base_url or DEFAULT_BASE_URL, api_key, models, timeout, extra_headers, health_path=health_path
        )
