"""Local Ollama via its OpenAI-compatible ``/v1`` endpoint (no key).

``tool_choice`` is unsupported on ``/v1`` (catalog quirk ``no_tool_choice``). The default
context is small on low-VRAM machines; set ``OLLAMA_CONTEXT_LENGTH`` on the server.
"""

from __future__ import annotations

from pydantic import SecretStr

from app.llm.base import ModelInfo
from app.llm.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "http://localhost:11434"
ENV_VAR = "OLLAMA_BASE_URL"


def openai_base_url(base_url: str) -> str:
    """Normalize an Ollama server URL (``http://host:11434`` or ``.../v1``) to the ``/v1`` root."""
    url = base_url.strip().rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


class OllamaProvider(OpenAICompatibleProvider):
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
            "ollama",
            openai_base_url(base_url or DEFAULT_BASE_URL),
            api_key,
            models,
            timeout,
            extra_headers,
            health_path=health_path,
            placeholder_key="ollama",
        )
