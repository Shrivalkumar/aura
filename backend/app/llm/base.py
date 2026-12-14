"""Provider-independent LLM contract.

Every provider adapter implements ``LLMProvider``. Capabilities are explicit per
*model* (not per provider), because free models differ widely in what they
support (vision, tools, structured output).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.errors import LLMCapabilityUnsupported

EmbedInputType = Literal["query", "document"]
"""Role of the text being embedded, for models with asymmetric retrieval embeddings.

``"query"`` for search queries, ``"document"`` for content being indexed. ``None`` means
unspecified; providers then use their default behaviour. Providers without an equivalent ignore it.
"""


class Capability(StrEnum):
    CHAT = "chat"
    TOOLS = "tools"
    STRUCTURED = "structured"  # json_schema response_format (or emulation via JSON mode)
    VISION = "vision"
    STREAM = "stream"
    EMBEDDINGS = "embeddings"


class Purpose(StrEnum):
    """Why a call is made. The router maps purposes to capability requirements."""

    PLANNING = "planning"
    ACTION = "action"
    VISION = "vision"
    STRUCTURED = "structured"
    SUMMARIZATION = "summarization"
    VERIFICATION = "verification"
    EMBEDDINGS = "embeddings"
    GENERAL = "general"


class ModelInfo(BaseModel):
    id: str
    provider: str
    capabilities: frozenset[Capability]
    context_window: int | None = None
    tier: Literal["strong", "fast", "small"] = "fast"
    embedding_dim: int | None = None
    # Provider-specific quirks, e.g. {"no_tools_with_response_format": True}
    quirks: dict[str, Any] = Field(default_factory=dict)
    # USD per 1M tokens; None = unknown/free. Never invented.
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None


class ImagePart(BaseModel):
    type: Literal["image"] = "image"
    media_type: str = "image/png"
    data_b64: str


class TextPart(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str | None = None


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[TextPart | ImagePart] = ""
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class Usage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMResponse(BaseModel):
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    parsed: dict[str, Any] | None = None  # for structured output
    usage: Usage = Field(default_factory=Usage)
    model: str
    provider: str
    finish_reason: str | None = None
    duration_ms: float = 0.0


class GenerationParams(BaseModel):
    temperature: float | None = 0.2
    max_tokens: int | None = 2048
    timeout_s: float | None = None


class LLMProvider(ABC):
    """Adapter for one provider. Stateless apart from its HTTP client."""

    name: str

    @abstractmethod
    def models(self) -> list[ModelInfo]: ...

    def model_info(self, model: str) -> ModelInfo:
        for m in self.models():
            if m.id == model:
                return m
        raise LLMCapabilityUnsupported(f"model {model} not in {self.name} catalog")

    def require(self, model: str, cap: Capability) -> ModelInfo:
        info = self.model_info(model)
        if cap not in info.capabilities:
            raise LLMCapabilityUnsupported(f"{self.name}/{model} does not support {cap.value}")
        return info

    @abstractmethod
    async def generate(
        self, model: str, messages: list[Message], params: GenerationParams | None = None
    ) -> LLMResponse: ...

    @abstractmethod
    async def generate_structured(
        self,
        model: str,
        messages: list[Message],
        schema: dict[str, Any],
        schema_name: str = "output",
        params: GenerationParams | None = None,
    ) -> LLMResponse: ...

    @abstractmethod
    async def generate_with_tools(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]],
        tool_choice: Literal["auto", "required", "none"] = "auto",
        params: GenerationParams | None = None,
    ) -> LLMResponse: ...

    async def generate_stream(
        self, model: str, messages: list[Message], params: GenerationParams | None = None
    ) -> AsyncIterator[str]:
        raise LLMCapabilityUnsupported(f"{self.name} does not implement streaming")
        yield ""  # pragma: no cover

    async def analyze_image(
        self, model: str, prompt: str, image: ImagePart, params: GenerationParams | None = None
    ) -> LLMResponse:
        self.require(model, Capability.VISION)
        return await self.generate(model, [Message(role="user", content=[TextPart(text=prompt), image])], params)

    async def embed(
        self, model: str, texts: list[str], *, input_type: EmbedInputType | None = None
    ) -> list[list[float]]:
        """Embed ``texts``. ``input_type`` is a hint; adapters that cannot use it ignore it."""
        raise LLMCapabilityUnsupported(f"{self.name} does not implement embeddings")

    @abstractmethod
    async def health_check(self) -> tuple[bool, str]: ...

    async def aclose(self) -> None:  # noqa: B027
        pass
