"""LLMRouter tests: routing, retries, fallback, circuit breaker, structured repair."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

import httpx
import pytest
import respx
from pydantic import BaseModel, SecretStr

from app.core.errors import (
    AuthenticationFailed,
    ContextOverflow,
    InvalidModelOutput,
    LLMCapabilityUnsupported,
    LLMTimeout,
    NoProviderAvailable,
    ProviderNotConfigured,
    ProviderUnavailable,
    RateLimited,
)
from app.llm.base import (
    Capability,
    GenerationParams,
    ImagePart,
    LLMProvider,
    LLMResponse,
    Message,
    ModelInfo,
    Purpose,
    ToolCall,
    Usage,
)
from app.llm.providers import BillingRequired, GeminiProvider, GroqProvider
from app.llm.registry import Catalog, ProviderRegistry
from app.llm.router import CallRecord, LLMRouter

CHAT = frozenset({Capability.CHAT, Capability.TOOLS, Capability.STRUCTURED})
USER = [Message(role="user", content="hi")]

Step = Any  # an LLMResponse, an exception instance, or a callable(messages) -> LLMResponse


class FakeProvider(LLMProvider):
    """Deterministic provider: pops scripted results per operation."""

    def __init__(self, name: str, models: list[ModelInfo], script: list[Step] | None = None) -> None:
        self.name = name
        self._models = models
        self.script: list[Step] = list(script or [])
        self.calls: list[tuple[str, str, list[Message]]] = []

    def models(self) -> list[ModelInfo]:
        return self._models

    def _next(self, op: str, model: str, messages: list[Message]) -> LLMResponse:
        self.calls.append((op, model, messages))
        if not self.script:
            return LLMResponse(text="default", model=model, provider=self.name)
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            return step(messages)
        return step

    async def generate(
        self, model: str, messages: list[Message], params: GenerationParams | None = None
    ) -> LLMResponse:
        return self._next("generate", model, messages)

    async def generate_structured(
        self,
        model: str,
        messages: list[Message],
        schema: dict[str, Any],
        schema_name: str = "output",
        params: GenerationParams | None = None,
    ) -> LLMResponse:
        return self._next("generate_structured", model, messages)

    async def generate_with_tools(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]],
        tool_choice: Literal["auto", "required", "none"] = "auto",
        params: GenerationParams | None = None,
    ) -> LLMResponse:
        return self._next("generate_with_tools", model, messages)

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        self.calls.append(("embed", model, []))
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, BaseException):
                raise step
        return [[0.1, 0.2] for _ in texts]

    async def health_check(self) -> tuple[bool, str]:
        return True, "ok"


def model(pid: str, mid: str, caps: frozenset[Capability] = CHAT, tier: str = "fast", **kw: Any) -> ModelInfo:
    return ModelInfo(id=mid, provider=pid, capabilities=caps, tier=tier, **kw)  # type: ignore[arg-type]


def resp(text: str = "ok", parsed: dict[str, Any] | None = None, provider: str = "p", **kw: Any) -> LLMResponse:
    return LLMResponse(
        text=text, parsed=parsed, model="m", provider=provider, usage=Usage(input_tokens=10, output_tokens=5), **kw
    )


def make_catalog(
    routing: dict[str, list[tuple[str, str]]], providers: dict[str, dict[str, Any]] | None = None
) -> Catalog:
    return Catalog.model_validate(
        {
            "providers": providers or {},
            "routing": {k: [{"provider": p, "model": m} for p, m in v] for k, v in routing.items()},
        }
    )


class Harness:
    def __init__(self, providers: list[FakeProvider], catalog: Catalog, max_retries: int = 2) -> None:
        self.registry = ProviderRegistry(catalog)
        for p in providers:
            self.registry.register(p)
        self.records: list[CallRecord] = []
        self.sleeps: list[float] = []
        self.now = 1000.0

        async def on_call(rec: CallRecord) -> None:
            self.records.append(rec)

        async def sleep(s: float) -> None:
            self.sleeps.append(s)

        self.router = LLMRouter(
            self.registry,
            catalog,
            max_retries=max_retries,
            on_call=on_call,
            sleep=sleep,
            clock=lambda: self.now,
            rng=lambda: 0.5,
        )


@pytest.fixture
def two() -> Callable[..., Harness]:
    def factory(a_script: list[Step] | None = None, b_script: list[Step] | None = None, **kw: Any) -> Harness:
        a = FakeProvider("a", [model("a", "a1", tier="strong")], a_script)
        b = FakeProvider("b", [model("b", "b1", tier="fast")], b_script)
        cat = make_catalog({p.value: [("a", "a1"), ("b", "b1")] for p in Purpose})
        return Harness([a, b], cat, **kw)

    return factory


def prov(h: Harness, name: str) -> FakeProvider:
    p = h.registry.get(name)
    assert isinstance(p, FakeProvider)
    return p


# -------------------------------------------------------------- candidates
def test_candidates_order_filter_and_fallback_tiers() -> None:
    a = FakeProvider(
        "a",
        [
            model("a", "a-strong", tier="strong"),
            model("a", "a-fast", tier="fast"),
            model("a", "a-vision", CHAT | {Capability.VISION}, tier="small"),
        ],
    )
    b = FakeProvider("b", [model("b", "b-fast"), model("b", "b-emb", frozenset({Capability.EMBEDDINGS}))])
    c = FakeProvider("c", [model("c", "c-strong", tier="strong")])
    cat = make_catalog(
        {"planning": [("x", "unconfigured"), ("b", "b-fast"), ("a", "missing-model")], "action": []},
        providers={"c": {"auto_fallback": False, "models": {}}},
    )
    h = Harness([a, b, c], cat)
    plan = h.router.candidates(Purpose.PLANNING)
    assert [(x.provider, x.model.id) for x in plan] == [
        ("b", "b-fast"),
        ("a", "a-strong"),
        ("a", "a-fast"),
        ("a", "a-vision"),
    ]
    assert plan[0].reason.startswith("primary route")
    assert "capability fallback" in plan[1].reason
    action = h.router.candidates(Purpose.ACTION)
    assert [x.model.tier for x in action] == ["fast", "fast", "strong", "small"]
    vision = h.router.candidates(Purpose.VISION)
    assert [x.model.id for x in vision] == ["a-vision"]
    assert [x.model.id for x in h.router.candidates(Purpose.EMBEDDINGS)] == ["b-emb"]
    assert h.router.available(Purpose.VISION)
    routes = {r["purpose"]: r["candidates"] for r in h.router.routes()}
    assert routes["vision"] == [{"provider": "a", "model": "a-vision"}]
    assert set(routes) == {p.value for p in Purpose}


async def test_no_candidates_raises_provider_not_configured() -> None:
    cat = Catalog.model_validate(
        {
            "providers": {
                "gemini": {"models": {"g": {"capabilities": ["chat", "vision"]}}},
                "groq": {"models": {"q": {"capabilities": ["chat"]}}},
            },
            "routing": {},
        }
    )
    h = Harness([], cat)
    assert not h.router.available(Purpose.VISION)
    with pytest.raises(ProviderNotConfigured) as ei:
        await h.router.analyze_image("x", ImagePart(data_b64="QQ=="))
    assert "GEMINI_API_KEY" in str(ei.value) and "GROQ_API_KEY" not in str(ei.value)
    with pytest.raises(ProviderNotConfigured) as ei2:
        await h.router.embed(["x"])
    assert "AURA_LLM_CONFIG_FILE" in str(ei2.value)


# ----------------------------------------------------------------- success
async def test_generate_success_emits_record(two: Callable[..., Harness]) -> None:
    h = two([resp("hello")])
    out = await h.router.generate(Purpose.PLANNING, USER, task_id="t1")
    assert out.text == "hello"
    assert len(h.records) == 1
    r = h.records[0]
    assert (r.provider, r.model, r.purpose, r.operation) == ("a", "a1", "planning", "generate")
    assert r.success and r.task_id == "t1" and r.retries == 0 and r.error_code is None
    assert r.input_tokens == 10 and r.output_tokens == 5
    assert r.estimated_cost_usd is None  # prices unknown -> None, never 0
    assert "primary route" in r.routing_reason


async def test_cost_estimated_when_prices_known() -> None:
    p = FakeProvider("a", [model("a", "a1", input_price_per_mtok=1.0, output_price_per_mtok=2.0)], [resp()])
    h = Harness([p], make_catalog({"general": [("a", "a1")]}))
    await h.router.generate(Purpose.GENERAL, USER)
    assert h.records[0].estimated_cost_usd == pytest.approx(10 * 1e-6 + 5 * 2e-6)


async def test_tools_and_image_and_embed(two: Callable[..., Harness]) -> None:
    tc = ToolCall(id="1", name="click", arguments={"x": 1})
    h = two([resp(tool_calls=[tc])])
    out = await h.router.generate_with_tools(Purpose.ACTION, USER, [{"name": "click"}], "required")
    assert out.tool_calls[0].name == "click"
    assert h.records[-1].operation == "generate_with_tools"
    with pytest.raises(ProviderNotConfigured):  # fake models have no VISION capability
        await h.router.analyze_image("what", ImagePart(data_b64="QQ=="))

    emb = FakeProvider("e", [model("e", "emb-1", frozenset({Capability.EMBEDDINGS}))])
    he = Harness([emb], make_catalog({"embeddings": [("e", "emb-1")]}))
    vectors, model_id = await he.router.embed(["a", "b"])
    assert vectors == [[0.1, 0.2], [0.1, 0.2]] and model_id == "emb-1"
    assert he.records[0].operation == "embed" and he.records[0].input_tokens is None


async def test_analyze_image_routes_to_vision_model() -> None:
    v = FakeProvider("v", [model("v", "vis", CHAT | {Capability.VISION})])

    async def analyze(m: str, prompt: str, image: ImagePart, params: GenerationParams | None = None) -> LLMResponse:
        return resp(f"saw {prompt}")

    v.analyze_image = analyze  # type: ignore[method-assign, assignment]
    h = Harness([v], make_catalog({"vision": [("v", "vis")]}))
    out = await h.router.analyze_image("screen", ImagePart(data_b64="QQ=="))
    assert out.text == "saw screen" and h.records[0].operation == "analyze_image"


# ------------------------------------------------------- retries/fallback
async def test_retry_with_backoff_then_success(two: Callable[..., Harness]) -> None:
    h = two([ProviderUnavailable("503"), LLMTimeout("slow"), resp("finally")])
    out = await h.router.generate(Purpose.GENERAL, USER)
    assert out.text == "finally"
    assert h.sleeps == [pytest.approx(0.75), pytest.approx(1.5)]  # base 1s*2^n, jitter rng=0.5
    assert [r.success for r in h.records] == [False, False, True]
    assert [r.retries for r in h.records] == [0, 1, 2]
    assert h.records[0].error_code == "llm_provider_unavailable"
    assert "retry 2" in h.records[2].routing_reason


async def test_retry_after_respected(two: Callable[..., Harness]) -> None:
    h = two([RateLimited("429", retry_after_s=5.0), resp("ok")])
    await h.router.generate(Purpose.GENERAL, USER)
    assert h.sleeps == [pytest.approx(5.125)]
    assert prov(h, "b").calls == []


async def test_retry_after_over_cap_skips_to_next_provider_and_cools_down(two: Callable[..., Harness]) -> None:
    h = two([RateLimited("429", retry_after_s=60.0)], [resp("from b"), resp("from b again")])
    out = await h.router.generate(Purpose.GENERAL, USER)
    assert out.text == "from b"
    assert h.sleeps == []  # never sleeps longer than the cap
    assert h.router.cooldown_remaining("a/a1") == pytest.approx(60.0)  # per-model quota
    # Next call skips the cooling-down model entirely.
    await h.router.generate(Purpose.GENERAL, USER)
    assert len(prov(h, "a").calls) == 1
    assert "a/a1" in h.router.cooldowns()
    # After the cooldown expires, provider a is used again.
    h.now += 61
    await h.router.generate(Purpose.GENERAL, USER)
    assert len(prov(h, "a").calls) == 2


async def test_circuit_breaker_after_exhausted_rate_limits(two: Callable[..., Harness]) -> None:
    h = two([RateLimited("429"), RateLimited("429"), RateLimited("429")], [resp("b1"), resp("b2")], max_retries=2)
    out = await h.router.generate(Purpose.GENERAL, USER)
    assert out.text == "b1"
    assert len(prov(h, "a").calls) == 3
    assert h.router.cooldown_remaining("a/a1") == pytest.approx(30.0)
    await h.router.generate(Purpose.GENERAL, USER)
    assert len(prov(h, "a").calls) == 3  # breaker open


@pytest.mark.parametrize(
    "exc",
    [
        AuthenticationFailed("bad key"),
        BillingRequired("402"),
        LLMCapabilityUnsupported("nope"),
        InvalidModelOutput("garbage"),
        ContextOverflow("too long"),
    ],
)
async def test_non_retryable_errors_fall_back_without_retry(two: Callable[..., Harness], exc: Exception) -> None:
    h = two([exc], [resp("from b")])
    out = await h.router.generate(Purpose.GENERAL, USER)
    assert out.text == "from b"
    assert len(prov(h, "a").calls) == 1 and h.sleeps == []


async def test_auth_failure_marks_provider_unhealthy(two: Callable[..., Harness]) -> None:
    h = two([AuthenticationFailed("bad key")], [resp(), resp()])
    await h.router.generate(Purpose.GENERAL, USER)
    status = {s["name"]: s for s in h.registry.status()}
    assert status["a"]["healthy"] is False and "llm_auth_failed" in status["a"]["detail"]
    assert h.router.cooldown_remaining("a") == pytest.approx(300.0)
    await h.router.generate(Purpose.GENERAL, USER)
    assert len(prov(h, "a").calls) == 1


async def test_all_fail_raises_informative_error_with_bounded_attempts(two: Callable[..., Harness]) -> None:
    h = two([ProviderUnavailable("down")] * 10, [AuthenticationFailed("bad key")] * 10, max_retries=2)
    with pytest.raises(NoProviderAvailable) as ei:
        await h.router.generate(Purpose.GENERAL, USER)
    msg = str(ei.value)
    assert "a/a1" in msg and "b/b1" in msg and "llm_provider_unavailable" in msg and "llm_auth_failed" in msg
    total = len(prov(h, "a").calls) + len(prov(h, "b").calls)
    assert total <= 2 * (2 + 1)
    assert len(h.records) == total and not any(r.success for r in h.records)
    # Second call: both providers cooling down / skipped -> still bounded and informative.
    with pytest.raises(NoProviderAvailable) as ei2:
        await h.router.generate(Purpose.GENERAL, USER)
    assert "cooling down" in str(ei2.value)


async def test_zero_retries_never_retries(two: Callable[..., Harness]) -> None:
    h = two([ProviderUnavailable("down")], [ProviderUnavailable("down")], max_retries=0)
    with pytest.raises(NoProviderAvailable):
        await h.router.generate(Purpose.GENERAL, USER)
    assert len(h.records) == 2


async def test_on_call_failure_does_not_break_call(two: Callable[..., Harness]) -> None:
    h = two([resp("fine")])

    async def broken(_: CallRecord) -> None:
        raise RuntimeError("db down")

    h.router.on_call = broken
    assert (await h.router.generate(Purpose.GENERAL, USER)).text == "fine"


async def test_malformed_provider_output_becomes_invalid_output(two: Callable[..., Harness]) -> None:
    h = two([ValueError("weird")], [resp("b")])
    assert (await h.router.generate(Purpose.GENERAL, USER)).text == "b"
    assert h.records[0].error_code == "llm_invalid_output"


# -------------------------------------------------------------- structured
class Plan(BaseModel):
    summary: str
    steps: list[str]


async def test_structured_success(two: Callable[..., Harness]) -> None:
    h = two([resp(parsed={"summary": "s", "steps": ["a"]})])
    obj, raw = await h.router.generate_structured(Purpose.PLANNING, USER, Plan)
    assert obj == Plan(summary="s", steps=["a"]) and raw.parsed is not None
    assert h.records[0].operation == "generate_structured"


async def test_structured_validation_failure_repairs_once_on_same_model(two: Callable[..., Harness]) -> None:
    h = two([resp(text='{"summary": 1}', parsed={"summary": 1}), resp(parsed={"summary": "s", "steps": []})])
    obj, _ = await h.router.generate_structured(Purpose.PLANNING, USER, Plan)
    assert obj.summary == "s"
    calls = prov(h, "a").calls
    assert len(calls) == 2
    repair = calls[1][2]
    assert repair[-2].role == "assistant" and repair[-2].content == '{"summary": 1}'
    assert repair[-1].role == "user" and "steps" in str(repair[-1].content)
    assert "repair attempt" in h.records[1].routing_reason
    assert h.records[0].error_code == "llm_invalid_output" and h.records[0].input_tokens == 10
    assert h.sleeps == []


async def test_structured_repair_failure_falls_back(two: Callable[..., Harness]) -> None:
    bad = resp(parsed={"nope": True})
    h = two([bad, bad, resp(parsed={"summary": "never", "steps": []})], [resp(parsed={"summary": "b", "steps": []})])
    obj, raw = await h.router.generate_structured(Purpose.PLANNING, USER, Plan)
    assert obj.summary == "b"
    assert len(prov(h, "a").calls) == 2  # original + exactly one repair


async def test_structured_unparseable_json_from_provider_is_repaired(two: Callable[..., Harness]) -> None:
    err = InvalidModelOutput("no json", details={"raw_output": "I think the plan is..."})
    h = two([err, resp(parsed={"summary": "s", "steps": []})])
    obj, _ = await h.router.generate_structured(Purpose.PLANNING, USER, Plan)
    assert obj.summary == "s"
    assert prov(h, "a").calls[1][2][-2].content == "I think the plan is..."


# --------------------------------------------- end-to-end with real adapters
@respx.mock
async def test_fallback_across_real_providers_with_respx() -> None:
    key_g, key_q = "AIzaFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE12", "gsk_FAKEFAKEFAKEFAKEFAKE1234"
    caps = frozenset({Capability.CHAT})
    g = GeminiProvider(SecretStr(key_g), [model("gemini", "gm", caps)])
    q = GroqProvider(SecretStr(key_q), [model("groq", "qm", caps)])
    cat = make_catalog({"general": [("gemini", "gm"), ("groq", "qm")]})
    registry = ProviderRegistry(cat)
    registry.register(g)
    registry.register(q)
    respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(503, json={"error": {"message": "UNAVAILABLE"}})
    )
    groq_route = respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": "hi from groq"}}], "usage": {"prompt_tokens": 3}}
        )
    )
    records: list[CallRecord] = []

    async def on_call(r: CallRecord) -> None:
        records.append(r)

    async def no_sleep(_: float) -> None:
        return None

    router = LLMRouter(registry, cat, max_retries=1, on_call=on_call, sleep=no_sleep)
    out = await router.generate(Purpose.GENERAL, USER)
    assert out.text == "hi from groq" and out.provider == "groq"
    assert [(r.provider, r.success) for r in records] == [("gemini", False), ("gemini", False), ("groq", True)]
    assert json.loads(groq_route.calls[0].request.content)["model"] == "qm"
    for r in records:
        dumped = r.model_dump_json()
        assert key_g not in dumped and key_q not in dumped
    await registry.aclose()


@respx.mock
async def test_no_provider_error_never_contains_keys() -> None:
    key = "gsk_SECRETSECRETSECRET123456"
    q = GroqProvider(SecretStr(key), [model("groq", "qm", frozenset({Capability.CHAT}))])
    cat = make_catalog({"general": [("groq", "qm")]})
    registry = ProviderRegistry(cat)
    registry.register(q)
    respx.post("https://api.groq.com/openai/v1/chat/completions").mock(
        return_value=httpx.Response(401, json={"error": {"message": f"Invalid API Key {key}"}})
    )
    router = LLMRouter(registry, cat, max_retries=0)
    with pytest.raises(NoProviderAvailable) as ei:
        await router.generate(Purpose.GENERAL, USER)
    assert key not in str(ei.value) and key not in repr(ei.value) and key not in json.dumps(ei.value.to_dict())
    assert key not in json.dumps(registry.status())
    await registry.aclose()


async def test_rate_limit_on_one_model_does_not_block_other_models_of_same_provider() -> None:
    """Gemini-style per-model quotas: a 429 on one model must not skip a sibling model."""
    a = FakeProvider(
        "a",
        [model("a", "big", tier="strong"), model("a", "lite")],
        [RateLimited("429 quota for big"), resp("from lite")],
    )
    cat = make_catalog({p.value: [("a", "big"), ("a", "lite")] for p in Purpose})
    h = Harness([a], cat, max_retries=0)
    out = await h.router.generate(Purpose.GENERAL, USER)
    assert out.text == "from lite"
    assert h.router.cooldown_remaining("a/big") > 0
    assert h.router.cooldown_remaining("a") == 0


async def test_account_wide_daily_cap_cools_down_whole_provider() -> None:
    a = FakeProvider(
        "a", [model("a", "m1"), model("a", "m2")], [RateLimited("Rate limit exceeded: free-models-per-day")]
    )
    b = FakeProvider("b", [model("b", "b1")], [resp("from b")])
    cat = make_catalog({p.value: [("a", "m1"), ("a", "m2"), ("b", "b1")] for p in Purpose})
    h = Harness([a, b], cat, max_retries=0)
    out = await h.router.generate(Purpose.GENERAL, USER)
    assert out.text == "from b"
    assert len(a.calls) == 1  # m2 skipped: the whole account is capped
    assert h.router.cooldown_remaining("a") > 0


async def test_gemini_quota_message_mentioning_billing_is_per_model() -> None:
    msg = (
        "gemini/gemini-3.8-flash: rate limited (HTTP 429): You exceeded your current quota, please check your "
        "plan and billing details. Quota exceeded for metric: generate_content_free_tier_requests, "
        "quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    )
    a = FakeProvider("a", [model("a", "big", tier="strong"), model("a", "lite")], [RateLimited(msg), resp("lite ok")])
    cat = make_catalog({p.value: [("a", "big"), ("a", "lite")] for p in Purpose})
    h = Harness([a], cat, max_retries=0)
    assert (await h.router.generate(Purpose.GENERAL, USER)).text == "lite ok"
    assert h.router.cooldown_remaining("a") == 0
