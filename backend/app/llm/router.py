"""Purpose-based LLM routing with bounded retries, fallback and per-provider cooldowns.

For each call the router builds an ordered candidate list (``candidates``), then tries
each candidate in turn:

- retryable errors (rate limit, 5xx, timeout) are retried on the same candidate up to
  ``max_retries`` times with exponential backoff + jitter (``retry-after`` respected,
  capped at ``max_backoff_s``; a longer ``retry-after`` skips to the next candidate);
- structured output that fails validation gets ONE repair attempt on the same model;
- any other ``LLMError`` falls back to the next candidate without retrying;
- RateLimited opens a per-provider cooldown (circuit breaker); AuthenticationFailed and
  billing errors open a longer cooldown and mark the provider unhealthy.

Total attempts are bounded by ``len(candidates) * (max_retries + 1)``. Every attempt
emits a ``CallRecord`` via ``on_call``.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field, ValidationError

from app.core.errors import (
    AuthenticationFailed,
    InvalidModelOutput,
    LLMError,
    NoProviderAvailable,
    ProviderNotConfigured,
    RateLimited,
)
from app.llm.base import (
    Capability,
    EmbedInputType,
    GenerationParams,
    ImagePart,
    LLMProvider,
    LLMResponse,
    Message,
    ModelInfo,
    Purpose,
    Usage,
)
from app.llm.providers import PROVIDER_ENV_VARS
from app.llm.registry import Catalog, ProviderRegistry
from app.llm.structured import model_schema, repair_messages, validation_error_summary
from app.observability.logging import get_logger, redact_text

log = get_logger("aura.llm.router")

T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")

PURPOSE_CAPS: dict[Purpose, frozenset[Capability]] = {
    Purpose.PLANNING: frozenset({Capability.CHAT}),
    Purpose.ACTION: frozenset({Capability.CHAT}),
    Purpose.VISION: frozenset({Capability.VISION}),
    Purpose.STRUCTURED: frozenset({Capability.CHAT}),
    Purpose.SUMMARIZATION: frozenset({Capability.CHAT}),
    Purpose.VERIFICATION: frozenset({Capability.CHAT}),
    Purpose.EMBEDDINGS: frozenset({Capability.EMBEDDINGS}),
    Purpose.GENERAL: frozenset({Capability.CHAT}),
}

_STRONG_FIRST = ("strong", "fast", "small")
_FAST_FIRST = ("fast", "strong", "small")
TIER_PREFERENCE: dict[Purpose, tuple[str, ...]] = {
    Purpose.PLANNING: _STRONG_FIRST,
    Purpose.ACTION: _FAST_FIRST,
    Purpose.VISION: _STRONG_FIRST,
    Purpose.STRUCTURED: _STRONG_FIRST,
    Purpose.SUMMARIZATION: _FAST_FIRST,
    Purpose.VERIFICATION: _STRONG_FIRST,
    Purpose.EMBEDDINGS: _FAST_FIRST,
    Purpose.GENERAL: _STRONG_FIRST,
}

_PROVIDER_WIDE_ERRORS = ("llm_auth_failed", "billing_required")


class CallRecord(BaseModel):
    """One attempt against one provider/model (success or failure)."""

    task_id: str | None = None
    provider: str
    model: str
    purpose: str
    operation: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_ms: float
    retries: int = 0
    success: bool
    error_code: str | None = None
    estimated_cost_usd: float | None = None
    routing_reason: str
    ts: datetime = Field(default_factory=lambda: datetime.now(UTC))


OnCall = Callable[[CallRecord], Awaitable[None]]


# Explicit account-wide caps (e.g. OpenRouter "free-models-per-day"). Deliberately narrow: Gemini's
# per-model quota errors mention "plan and billing", so generic words must not match.
_ACCOUNT_WIDE_MARKERS = ("free-models-per-day", "free-models-per-min", "per-day limit for all models")
_PER_MODEL_MARKERS = ("permodel", "per_model", "per model")


def _is_account_wide_limit(exc: LLMError) -> bool:
    text = (exc.message or "").lower()
    if any(m in text for m in _PER_MODEL_MARKERS):
        return False
    return any(m in text for m in _ACCOUNT_WIDE_MARKERS)


@dataclass(frozen=True)
class Candidate:
    provider: str
    model: ModelInfo
    reason: str


@dataclass
class _AttemptState:
    """Per-candidate state shared with an operation's attempt function."""

    repair_raw: str | None = None
    repair_error: str | None = None
    repaired: bool = False
    repair_attempt: int | None = None
    supports_repair: bool = False


def estimate_cost(info: ModelInfo, usage: Usage | None) -> float | None:
    """USD cost if both prices and both token counts are known, else ``None``."""
    if usage is None or info.input_price_per_mtok is None or info.output_price_per_mtok is None:
        return None
    if usage.input_tokens is None or usage.output_tokens is None:
        return None
    return round(
        usage.input_tokens * info.input_price_per_mtok / 1e6 + usage.output_tokens * info.output_price_per_mtok / 1e6,
        8,
    )


class LLMRouter:
    def __init__(
        self,
        registry: ProviderRegistry,
        catalog: Catalog | None = None,
        max_retries: int = 2,
        on_call: OnCall | None = None,
        *,
        backoff_base_s: float = 1.0,
        max_backoff_s: float = 20.0,
        rate_limit_cooldown_s: float = 30.0,
        auth_cooldown_s: float = 300.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self.registry = registry
        self.catalog = catalog or registry.catalog
        self.max_retries = max(0, int(max_retries))
        self.on_call = on_call
        self.backoff_base_s = backoff_base_s
        self.max_backoff_s = max_backoff_s
        self.rate_limit_cooldown_s = rate_limit_cooldown_s
        self.auth_cooldown_s = auth_cooldown_s
        self._sleep = sleep
        self._clock = clock
        self._rng = rng
        self._cooldowns: dict[str, tuple[float, str]] = {}

    # ------------------------------------------------------------- candidates
    def _find_model(self, provider: str, model: str) -> ModelInfo | None:
        if not self.registry.is_configured(provider):
            return None
        return next((m for m in self.registry.get(provider).models() if m.id == model), None)

    def required_caps(self, purpose: Purpose, extra: Iterable[Capability] | None = None) -> frozenset[Capability]:
        return PURPOSE_CAPS.get(purpose, frozenset({Capability.CHAT})) | frozenset(extra or ())

    def candidates(self, purpose: Purpose, required_caps: Iterable[Capability] | None = None) -> list[Candidate]:
        """Ordered candidates: routing table entries first, then capability-matched fallbacks."""
        required = self.required_caps(purpose, required_caps)
        out: list[Candidate] = []
        seen: set[tuple[str, str]] = set()
        for rc in self.catalog.routing.get(purpose, []):
            info = self._find_model(rc.provider, rc.model)
            if info is None or not required <= info.capabilities or (rc.provider, rc.model) in seen:
                continue
            reason = (
                f"primary route for {purpose.value}" if not out else f"routing fallback #{len(out)} for {purpose.value}"
            )
            out.append(Candidate(rc.provider, info, reason))
            seen.add((rc.provider, rc.model))
        extras: list[tuple[str, ModelInfo]] = []
        for pname in self.registry.configured():
            pc = self.catalog.providers.get(pname)
            if pc is not None and not pc.auto_fallback:
                continue
            for info in self.registry.get(pname).models():
                if (pname, info.id) in seen or not required <= info.capabilities:
                    continue
                extras.append((pname, info))
                seen.add((pname, info.id))
        order = TIER_PREFERENCE.get(purpose, _STRONG_FIRST)
        extras.sort(key=lambda pm: order.index(pm[1].tier) if pm[1].tier in order else len(order))
        out.extend(Candidate(p, m, f"capability fallback ({m.tier} tier) for {purpose.value}") for p, m in extras)
        return out

    def routes(self) -> list[dict[str, Any]]:
        """``Route[]`` for ``GET /api/llm/routing``: effective candidates per purpose."""
        return [
            {
                "purpose": p.value,
                "candidates": [{"provider": c.provider, "model": c.model.id} for c in self.candidates(p)],
            }
            for p in Purpose
        ]

    def available(self, purpose: Purpose) -> bool:
        return bool(self.candidates(purpose))

    # -------------------------------------------------------------- cooldowns
    def cooldown_remaining(self, provider: str) -> float:
        entry = self._cooldowns.get(provider)
        if entry is None:
            return 0.0
        remaining = entry[0] - self._clock()
        if remaining <= 0:
            self._cooldowns.pop(provider, None)
            return 0.0
        return remaining

    def cooldowns(self) -> dict[str, dict[str, Any]]:
        return {
            p: {"remaining_s": round(self.cooldown_remaining(p), 1), "reason": reason}
            for p, (_, reason) in list(self._cooldowns.items())
            if self.cooldown_remaining(p) > 0
        }

    def reset_cooldowns(self) -> None:
        self._cooldowns.clear()

    def _open_cooldown(self, provider: str, seconds: float, reason: str) -> None:
        until = self._clock() + max(0.0, seconds)
        current = self._cooldowns.get(provider)
        if current is None or current[0] < until:
            self._cooldowns[provider] = (until, reason)
        log.warning("llm_cooldown", target=provider, seconds=round(seconds, 1), reason=reason)

    def _backoff(self, attempt: int) -> float:
        delay = min(self.max_backoff_s, self.backoff_base_s * (2**attempt))
        return min(self.max_backoff_s, delay / 2 + self._rng() * delay / 2)

    # ------------------------------------------------------------------- core
    def _not_configured_message(self, purpose: Purpose, caps: frozenset[Capability]) -> str:
        capable: list[str] = []
        for name in self.catalog.providers:
            if any(caps <= m.capabilities for m in self.catalog.model_infos(name)):
                env = PROVIDER_ENV_VARS.get(name)
                if env:
                    capable.append(f"{env} ({name})")
        need = ", ".join(sorted(c.value for c in caps))
        if not capable:
            return (
                f"No LLM model can handle purpose '{purpose.value}' (requires: {need}). "
                "Add a capable model to the catalog via AURA_LLM_CONFIG_FILE."
            )
        return (
            f"No configured LLM provider can handle purpose '{purpose.value}' (requires: {need}). "
            f"Set one of these environment variables (e.g. in .env): {', '.join(capable)}."
        )

    async def _emit(self, record: CallRecord) -> None:
        if self.on_call is None:
            return
        try:
            await self.on_call(record)
        except Exception as exc:  # usage recording must never break a model call
            log.warning("llm_on_call_failed", error=type(exc).__name__)

    async def _execute(
        self,
        purpose: Purpose,
        operation: str,
        caps: frozenset[Capability],
        task_id: str | None,
        attempt_fn: Callable[[LLMProvider, ModelInfo, _AttemptState], Awaitable[R]],
        usage_fn: Callable[[R], Usage | None],
        *,
        supports_repair: bool = False,
    ) -> R:
        cands = self.candidates(purpose, caps)
        if not cands:
            raise ProviderNotConfigured(self._not_configured_message(purpose, self.required_caps(purpose, caps)))
        failures: list[str] = []
        attempts: list[dict[str, Any]] = []
        for cand in cands:
            label = f"{cand.provider}/{cand.model.id}"
            remaining = self.cooldown_remaining(cand.provider)
            if remaining > 0:
                failures.append(f"{label}: skipped (provider cooling down {remaining:.0f}s)")
                continue
            remaining = self.cooldown_remaining(label)
            if remaining > 0:
                failures.append(f"{label}: skipped (model cooling down {remaining:.0f}s)")
                continue
            provider = self.registry.get(cand.provider)
            state = _AttemptState(supports_repair=supports_repair)
            attempt = 0
            while attempt <= self.max_retries:
                reason = cand.reason
                if attempt:
                    reason += f"; retry {attempt}"
                if state.repair_attempt == attempt:
                    reason += " (repair attempt)"
                started = time.perf_counter()
                try:
                    try:
                        result = await attempt_fn(provider, cand.model, state)
                    except (ValidationError, ValueError, TypeError, KeyError) as exc:
                        raise InvalidModelOutput(f"{label}: malformed provider output ({type(exc).__name__})") from None
                except LLMError as exc:
                    duration = round((time.perf_counter() - started) * 1000, 2)
                    in_tok = exc.details.get("input_tokens") if isinstance(exc.details, dict) else None
                    out_tok = exc.details.get("output_tokens") if isinstance(exc.details, dict) else None
                    await self._emit(
                        CallRecord(
                            task_id=task_id,
                            provider=cand.provider,
                            model=cand.model.id,
                            purpose=purpose.value,
                            operation=operation,
                            input_tokens=in_tok if isinstance(in_tok, int) else None,
                            output_tokens=out_tok if isinstance(out_tok, int) else None,
                            duration_ms=duration,
                            retries=attempt,
                            success=False,
                            error_code=exc.code,
                            estimated_cost_usd=None,
                            routing_reason=reason,
                        )
                    )
                    attempts.append({"provider": cand.provider, "model": cand.model.id, "error_code": exc.code})
                    log.info(
                        "llm_attempt_failed",
                        provider=cand.provider,
                        model=cand.model.id,
                        operation=operation,
                        attempt=attempt,
                        error_code=exc.code,
                    )
                    delay = self._decide(cand, exc, attempt, state)
                    if delay is None:
                        failures.append(f"{label}: {exc.code} ({redact_text(exc.message)[:160]})")
                        break
                    if delay > 0:
                        await self._sleep(delay)
                    attempt += 1
                    continue
                duration = round((time.perf_counter() - started) * 1000, 2)
                usage = usage_fn(result)
                await self._emit(
                    CallRecord(
                        task_id=task_id,
                        provider=cand.provider,
                        model=cand.model.id,
                        purpose=purpose.value,
                        operation=operation,
                        input_tokens=usage.input_tokens if usage else None,
                        output_tokens=usage.output_tokens if usage else None,
                        duration_ms=duration,
                        retries=attempt,
                        success=True,
                        error_code=None,
                        estimated_cost_usd=estimate_cost(cand.model, usage),
                        routing_reason=reason,
                    )
                )
                return result
            else:
                failures.append(f"{label}: retries exhausted")
        raise NoProviderAvailable(
            f"All LLM candidates failed for purpose '{purpose.value}' ({operation}): " + "; ".join(failures),
            details={"purpose": purpose.value, "operation": operation, "attempts": attempts},
        )

    def _decide(self, cand: Candidate, exc: LLMError, attempt: int, state: _AttemptState) -> float | None:
        """Return seconds to wait before retrying the same candidate, or None to fall back."""
        can_retry = attempt < self.max_retries
        if isinstance(exc, RateLimited):
            # Quotas are usually per model (e.g. Gemini), so cool down only this model and let the next
            # candidate from the same provider be tried. Account-wide caps (e.g. a provider's daily free
            # quota) cool down the whole provider.
            key = cand.provider if _is_account_wide_limit(exc) else f"{cand.provider}/{cand.model.id}"
            ra = exc.retry_after_s
            if ra is not None and ra > self.max_backoff_s:
                self._open_cooldown(key, ra, f"rate limited (retry-after {ra:.0f}s)")
                return None
            if can_retry:
                return min(self.max_backoff_s, ra + self._rng() * 0.25) if ra is not None else self._backoff(attempt)
            self._open_cooldown(key, max(ra or 0.0, self.rate_limit_cooldown_s), "rate limited")
            return None
        if isinstance(exc, AuthenticationFailed) or exc.code in _PROVIDER_WIDE_ERRORS:
            self._open_cooldown(cand.provider, self.auth_cooldown_s, exc.code)
            self.registry.set_health(cand.provider, False, f"{exc.code}: {exc.message}")
            return None
        if isinstance(exc, InvalidModelOutput):
            if state.supports_repair and not state.repaired and can_retry:
                details = exc.details if isinstance(exc.details, dict) else {}
                state.repaired = True
                state.repair_attempt = attempt + 1
                state.repair_raw = str(details.get("raw_output") or details.get("output_snippet") or "")
                state.repair_error = str(details.get("validation_errors") or exc.message)
                return 0.0
            return None
        if exc.retryable and can_retry:
            return self._backoff(attempt)
        return None

    # ------------------------------------------------------------- operations
    async def generate(
        self,
        purpose: Purpose,
        messages: list[Message],
        *,
        task_id: str | None = None,
        params: GenerationParams | None = None,
    ) -> LLMResponse:
        async def fn(provider: LLMProvider, info: ModelInfo, _: _AttemptState) -> LLMResponse:
            return await provider.generate(info.id, messages, params)

        return await self._execute(purpose, "generate", frozenset({Capability.CHAT}), task_id, fn, lambda r: r.usage)

    async def generate_structured(
        self,
        purpose: Purpose,
        messages: list[Message],
        output_model: type[T],
        *,
        task_id: str | None = None,
        params: GenerationParams | None = None,
    ) -> tuple[T, LLMResponse]:
        """Return a validated ``output_model`` instance and the raw response.

        On validation failure, one repair attempt is made on the same model (the error is
        sent back), then the router falls back to the next candidate.
        """
        schema = model_schema(output_model)
        name = output_model.__name__

        async def fn(provider: LLMProvider, info: ModelInfo, state: _AttemptState) -> tuple[T, LLMResponse]:
            msgs = messages
            if state.repaired and state.repair_error is not None:
                msgs = repair_messages(messages, state.repair_raw or "", state.repair_error, schema)
            resp = await provider.generate_structured(info.id, msgs, schema, name, params)
            try:
                obj = output_model.model_validate(resp.parsed)
            except ValidationError as exc:
                summary = validation_error_summary(exc)
                raise InvalidModelOutput(
                    f"{provider.name}/{info.id}: output does not match {name}: {summary}",
                    details={
                        "validation_errors": summary,
                        "raw_output": redact_text(resp.text[:4000]),
                        "input_tokens": resp.usage.input_tokens,
                        "output_tokens": resp.usage.output_tokens,
                    },
                ) from None
            return obj, resp

        return await self._execute(
            purpose,
            "generate_structured",
            frozenset({Capability.CHAT}),
            task_id,
            fn,
            lambda r: r[1].usage,
            supports_repair=True,
        )

    async def generate_with_tools(
        self,
        purpose: Purpose,
        messages: list[Message],
        tools: list[dict[str, Any]],
        tool_choice: Literal["auto", "required", "none"] = "auto",
        *,
        task_id: str | None = None,
        params: GenerationParams | None = None,
    ) -> LLMResponse:
        async def fn(provider: LLMProvider, info: ModelInfo, _: _AttemptState) -> LLMResponse:
            return await provider.generate_with_tools(info.id, messages, tools, tool_choice, params)

        return await self._execute(
            purpose, "generate_with_tools", frozenset({Capability.TOOLS}), task_id, fn, lambda r: r.usage
        )

    async def analyze_image(
        self,
        prompt: str,
        image: ImagePart,
        *,
        task_id: str | None = None,
        params: GenerationParams | None = None,
        purpose: Purpose = Purpose.VISION,
    ) -> LLMResponse:
        async def fn(provider: LLMProvider, info: ModelInfo, _: _AttemptState) -> LLMResponse:
            return await provider.analyze_image(info.id, prompt, image, params)

        return await self._execute(
            purpose, "analyze_image", frozenset({Capability.VISION}), task_id, fn, lambda r: r.usage
        )

    async def embed(
        self, texts: list[str], *, task_id: str | None = None, input_type: EmbedInputType | None = None
    ) -> tuple[list[list[float]], str]:
        """Embed texts. Returns ``(vectors, model_id)``.

        ``input_type`` (``"query"`` | ``"document"``) is forwarded to providers with asymmetric
        retrieval embeddings (Gemini, Cohere); others ignore it.

        Embedding spaces differ per model: store the returned model id with the index and
        re-embed when it changes (a fallback may pick a different model).
        """

        async def fn(provider: LLMProvider, info: ModelInfo, _: _AttemptState) -> tuple[list[list[float]], str]:
            if input_type is None:  # keep the plain call so adapters without the kwarg still work
                vectors = await provider.embed(info.id, texts)
            else:
                vectors = await provider.embed(info.id, texts, input_type=input_type)
            if len(vectors) != len(texts):
                raise InvalidModelOutput(
                    f"{provider.name}/{info.id}: got {len(vectors)} vectors for {len(texts)} texts"
                )
            if len({len(v) for v in vectors}) > 1:
                raise InvalidModelOutput(f"{provider.name}/{info.id}: inconsistent embedding dimensions")
            return vectors, info.id

        return await self._execute(
            Purpose.EMBEDDINGS, "embed", frozenset({Capability.EMBEDDINGS}), task_id, fn, lambda _r: None
        )
