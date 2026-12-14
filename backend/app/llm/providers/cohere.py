"""Cohere: chat via the OpenAI-compatibility API, embeddings via native ``/v2/embed``.

Trial keys allow 1,000 calls/month across all endpoints, so the catalog routes Cohere
for embeddings only and excludes it from automatic chat fallbacks.
Native embed requires ``input_type``; this adapter uses the model quirk ``input_type``
(default ``search_document``) and sends at most 96 texts per request.
"""

from __future__ import annotations

from typing import Any

from pydantic import SecretStr

from app.core.errors import InvalidModelOutput
from app.llm.base import Capability, ModelInfo
from app.llm.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://api.cohere.ai/compatibility/v1"
DEFAULT_NATIVE_BASE_URL = "https://api.cohere.com/v2"
ENV_VAR = "COHERE_API_KEY"
MAX_EMBED_TEXTS = 96


class CohereProvider(OpenAICompatibleProvider):
    def __init__(
        self,
        api_key: SecretStr | None,
        models: list[ModelInfo],
        *,
        base_url: str | None = None,
        native_base_url: str | None = None,
        timeout: float = 90.0,
        health_path: str | None = "https://api.cohere.com/v1/models?page_size=1",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            "cohere", base_url or DEFAULT_BASE_URL, api_key, models, timeout, extra_headers, health_path=health_path
        )
        self.native_base_url = (native_base_url or DEFAULT_NATIVE_BASE_URL).rstrip("/")

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        info = self.require(model, Capability.EMBEDDINGS)
        if not texts:
            return []
        input_type = str(info.quirks.get("input_type", "search_document"))
        batch = min(MAX_EMBED_TEXTS, max(1, int(info.quirks.get("embed_batch_size", MAX_EMBED_TEXTS))))
        vectors: list[list[float]] = []
        for start in range(0, len(texts), batch):
            chunk = texts[start : start + batch]
            body: dict[str, Any] = {
                "model": model,
                "input_type": input_type,
                "texts": chunk,
                "embedding_types": ["float"],
            }
            if info.embedding_dim:
                body["output_dimension"] = info.embedding_dim
            data = await self._request("POST", f"{self.native_base_url}/embed", json_body=body, model=model)
            floats = data.get("embeddings", {}).get("float") if isinstance(data, dict) else None
            if not isinstance(floats, list) or len(floats) != len(chunk):
                raise InvalidModelOutput(f"cohere/{model}: expected {len(chunk)} embeddings in 'embeddings.float'")
            vectors.extend([float(x) for x in v] for v in floats)
        return vectors
