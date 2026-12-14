# ADR-0004: httpx-based provider adapters over vendor SDKs
Date: 2026-12-14 · Status: accepted

**Context.** Most candidate free providers expose OpenAI-compatible endpoints (Gemini, Groq, OpenRouter, Cerebras, Ollama, Cohere compat). Vendor SDKs add dependencies and their own retry logic, which hides errors.

**Decision.** One `OpenAICompatibleProvider` built on httpx, configured with per-model quirk flags, plus thin per-provider factories. Native endpoints are used only where needed (Cohere embeddings). The model catalog and routing live in `llm/catalog.yaml` and can be overridden by `AURA_LLM_CONFIG_FILE`, because free model IDs change frequently.

**Consequences.** Full control over retries, error mapping and secret hygiene. Provider quirks must be tracked manually (documented in `docs/model-providers.md` with the date they were verified).
