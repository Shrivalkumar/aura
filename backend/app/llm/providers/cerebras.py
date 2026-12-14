"""Cerebras via its OpenAI-compatible endpoint (trial credit, not a permanent free tier).

Images must be base64 data URIs (the base adapter always sends base64).
``gpt-oss-120b`` rejects tools + response_format in one call.
"""

from __future__ import annotations

from pydantic import SecretStr

from app.llm.base import ModelInfo
from app.llm.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://api.cerebras.ai/v1"
ENV_VAR = "CEREBRAS_API_KEY"


class CerebrasProvider(OpenAICompatibleProvider):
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
            "cerebras", base_url or DEFAULT_BASE_URL, api_key, models, timeout, extra_headers, health_path=health_path
        )
