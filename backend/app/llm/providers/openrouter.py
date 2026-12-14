"""OpenRouter (``:free`` models) via its OpenAI-compatible endpoint.

Sends generic attribution headers. Models with the ``require_parameters`` quirk add
``provider.require_parameters=true`` so unsupported parameters are not silently ignored.
Health uses ``GET /key``, which validates the key without spending request quota.
"""

from __future__ import annotations

from pydantic import SecretStr

from app.llm.base import ModelInfo
from app.llm.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
ENV_VAR = "OPENROUTER_API_KEY"
DEFAULT_HEADERS = {"HTTP-Referer": "AURA", "X-Title": "AURA"}


class OpenRouterProvider(OpenAICompatibleProvider):
    def __init__(
        self,
        api_key: SecretStr | None,
        models: list[ModelInfo],
        *,
        base_url: str | None = None,
        timeout: float = 90.0,
        health_path: str | None = "/key",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        headers = {**DEFAULT_HEADERS, **(extra_headers or {})}
        super().__init__(
            "openrouter", base_url or DEFAULT_BASE_URL, api_key, models, timeout, headers, health_path=health_path
        )
