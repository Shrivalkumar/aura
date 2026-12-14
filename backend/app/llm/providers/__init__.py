"""Provider adapters. All speak HTTP via httpx; no vendor SDKs."""

from __future__ import annotations

from collections.abc import Callable

from app.llm.providers.cerebras import CerebrasProvider
from app.llm.providers.cohere import CohereProvider
from app.llm.providers.gemini import GeminiProvider
from app.llm.providers.groq import GroqProvider
from app.llm.providers.mistral import MistralProvider
from app.llm.providers.ollama import OllamaProvider
from app.llm.providers.openai_compat import BillingRequired, OpenAICompatibleProvider
from app.llm.providers.openrouter import OpenRouterProvider

# Constructors share the signature (api_key, models, *, base_url, timeout, health_path, extra_headers);
# CohereProvider additionally accepts native_base_url.
PROVIDER_CLASSES: dict[str, Callable[..., OpenAICompatibleProvider]] = {
    "gemini": GeminiProvider,
    "groq": GroqProvider,
    "openrouter": OpenRouterProvider,
    "cerebras": CerebrasProvider,
    "mistral": MistralProvider,
    "cohere": CohereProvider,
    "ollama": OllamaProvider,
}

# Environment variable that configures each provider (shown to users on errors/status).
PROVIDER_ENV_VARS: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "cohere": "COHERE_API_KEY",
    "ollama": "OLLAMA_BASE_URL",
}

__all__ = [
    "PROVIDER_CLASSES",
    "PROVIDER_ENV_VARS",
    "BillingRequired",
    "CerebrasProvider",
    "CohereProvider",
    "GeminiProvider",
    "GroqProvider",
    "MistralProvider",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "OpenRouterProvider",
]
