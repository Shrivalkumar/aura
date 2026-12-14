"""Google Gemini (AI Studio) via its OpenAI-compatible endpoint (beta).

Embeddings use the compat ``/embeddings`` route. Reasoning cannot be disabled on
Gemini 3/4 models, so budget ``max_tokens`` generously.

Asymmetric retrieval embeddings (``embed(..., input_type=...)``) are selected per model by the
quirk ``embed_task_mode``:

- ``task_type``: call the native ``models/{model}:batchEmbedContents`` route with
  ``taskType`` ``RETRIEVAL_QUERY`` / ``RETRIEVAL_DOCUMENT`` (gemini-embedding-001). The compat
  route has no task-type field.
- ``prefix``: models that reject ``task_type`` (gemini-embedding-2) take the task in the text:
  queries become ``task: search result | query: {text}``, documents ``title: none | text: {text}``.
- absent: ``input_type`` is ignored.

With ``input_type=None`` every model uses the compat route unchanged.
"""

from __future__ import annotations

from typing import Any

import httpx
from pydantic import SecretStr

from app.core.errors import InvalidModelOutput, LLMTimeout, ProviderUnavailable
from app.llm.base import Capability, EmbedInputType, ModelInfo
from app.llm.providers.openai_compat import OpenAICompatibleProvider, map_http_error
from app.observability.logging import redact_text

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
DEFAULT_NATIVE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
ENV_VAR = "GEMINI_API_KEY"
TASK_TYPES: dict[str, str] = {"query": "RETRIEVAL_QUERY", "document": "RETRIEVAL_DOCUMENT"}
MAX_NATIVE_BATCH = 100  # batchEmbedContents request limit


def prefix_for_task(text: str, input_type: EmbedInputType) -> str:
    """Prompt-prefix form of a retrieval task for models without ``task_type`` support."""
    if input_type == "query":
        return f"task: search result | query: {text}"
    return f"title: none | text: {text}"


class GeminiProvider(OpenAICompatibleProvider):
    def __init__(
        self,
        api_key: SecretStr | None,
        models: list[ModelInfo],
        *,
        base_url: str | None = None,
        native_base_url: str | None = None,
        timeout: float = 90.0,
        health_path: str | None = "/models",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            "gemini", base_url or DEFAULT_BASE_URL, api_key, models, timeout, extra_headers, health_path=health_path
        )
        self.native_base_url = (native_base_url or DEFAULT_NATIVE_BASE_URL).rstrip("/")
        # The native API authenticates with x-goog-api-key, not a Bearer token, so it gets its own client.
        native_headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key is not None:
            native_headers["x-goog-api-key"] = api_key.get_secret_value()
        self._native = httpx.AsyncClient(headers=native_headers, timeout=timeout)

    async def aclose(self) -> None:
        await super().aclose()
        await self._native.aclose()

    async def embed(
        self, model: str, texts: list[str], *, input_type: EmbedInputType | None = None
    ) -> list[list[float]]:
        info = self.require(model, Capability.EMBEDDINGS)
        mode = info.quirks.get("embed_task_mode")
        if not texts or input_type is None or mode is None:
            return await super().embed(model, texts)
        if mode == "prefix":
            return await super().embed(model, [prefix_for_task(t, input_type) for t in texts])
        if mode == "task_type":
            return await self._embed_native(model, texts, TASK_TYPES[input_type], info.embedding_dim)
        return await super().embed(model, texts)

    async def _embed_native(self, model: str, texts: list[str], task_type: str, dim: int | None) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), MAX_NATIVE_BATCH):
            chunk = texts[start : start + MAX_NATIVE_BATCH]
            requests: list[dict[str, Any]] = []
            for text in chunk:
                req: dict[str, Any] = {
                    "model": f"models/{model}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": task_type,
                }
                if dim:
                    req["outputDimensionality"] = dim
                requests.append(req)
            data = await self._native_post(f"models/{model}:batchEmbedContents", {"requests": requests}, model)
            items = data.get("embeddings") if isinstance(data, dict) else None
            if not isinstance(items, list) or len(items) != len(chunk):
                raise InvalidModelOutput(f"gemini/{model}: expected {len(chunk)} embeddings in 'embeddings'")
            for item in items:
                values = item.get("values") if isinstance(item, dict) else None
                if not isinstance(values, list) or not values:
                    raise InvalidModelOutput(f"gemini/{model}: embedding without 'values'")
                vectors.append([float(x) for x in values])
        return vectors

    async def _native_post(self, path: str, body: dict[str, Any], model: str) -> Any:
        url = f"{self.native_base_url}/{path}"
        try:
            resp = await self._native.post(url, json=body)
        except httpx.TimeoutException as exc:
            raise LLMTimeout(
                f"gemini: request timed out after {self.timeout:.0f}s ({type(exc).__name__})",
                details={"provider": self.name, "model": model},
            ) from None
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(
                f"gemini: connection failed ({type(exc).__name__}: {redact_text(str(exc))[:200]})",
                details={"provider": self.name, "model": model},
            ) from None
        if resp.status_code >= 400:
            raise map_http_error(self.name, resp.status_code, resp.headers, resp.text, model)
        try:
            return resp.json()
        except ValueError:
            raise ProviderUnavailable(
                f"gemini: non-JSON response (HTTP {resp.status_code})", details={"provider": self.name, "model": model}
            ) from None
