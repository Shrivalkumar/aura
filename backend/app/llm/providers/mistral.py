"""Mistral La Plateforme via its OpenAI-compatible endpoint.

Paid only: per the 2026-12-14 research, Free-mode keys get HTTP 402 (code 2314) until
pay-as-you-go is enabled. The registry configures it only when MISTRAL_API_KEY is set,
and 402 maps to the non-retryable ``billing_required`` error.
"""

from __future__ import annotations

from pydantic import SecretStr

from app.llm.base import ModelInfo
from app.llm.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://api.mistral.ai/v1"
ENV_VAR = "MISTRAL_API_KEY"


class MistralProvider(OpenAICompatibleProvider):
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
            "mistral", base_url or DEFAULT_BASE_URL, api_key, models, timeout, extra_headers, health_path=health_path
        )
