"""Provider adapter tests (respx HTTP mocks, no network)."""

from __future__ import annotations

import json
import traceback
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.core.errors import (
    AuthenticationFailed,
    CapabilityUnsupported,
    ContextOverflow,
    InvalidModelOutput,
    LLMError,
    LLMTimeout,
    ProviderUnavailable,
    RateLimited,
)
from app.llm.base import Capability, GenerationParams, ImagePart, Message, ModelInfo, TextPart, ToolCall
from app.llm.providers import (
    BillingRequired,
    CohereProvider,
    GeminiProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    OpenRouterProvider,
)
from app.llm.providers.openai_compat import parse_retry_after, parse_tool_arguments

KEY = "sk-test-SUPERSECRETKEY-1234567890abcdef"
BASE = "https://api.test/v1"
ALL = frozenset({Capability.CHAT, Capability.TOOLS, Capability.STRUCTURED, Capability.VISION, Capability.STREAM})


def mi(model_id: str, caps: frozenset[Capability] = ALL, **quirks: Any) -> ModelInfo:
    return ModelInfo(id=model_id, provider="testp", capabilities=caps, quirks=quirks)


MODELS = [
    mi("m-full", structured_mode="json_schema"),
    mi("m-obj", structured_mode="json_object"),
    mi("m-prompt", frozenset({Capability.CHAT, Capability.TOOLS})),
    mi("m-cohere", structured_mode="json_object", cohere_response_format=True),
    mi("m-or", structured_mode="json_schema", require_parameters=True),
    mi("m-ollama", no_tool_choice=True),
    mi("m-emb", frozenset({Capability.EMBEDDINGS}), embed_batch_size=2),
    mi("m-name", send_message_name=True, max_tokens_field="max_completion_tokens"),
]


def completion(content: str | None = "hello", tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return {
        "id": "x",
        "model": "m-full",
        "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 3},
    }


@pytest.fixture
async def provider():
    p = OpenAICompatibleProvider("testp", BASE, SecretStr(KEY), MODELS, timeout=5.0)
    yield p
    await p.aclose()


def sent(route: respx.Route, i: int = -1) -> dict[str, Any]:
    return json.loads(route.calls[i].request.content)


USER = [Message(role="user", content="hi")]


# ---------------------------------------------------------------- generate
@respx.mock
async def test_generate_success(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion()))
    resp = await provider.generate("m-full", USER, GenerationParams(temperature=0.1, max_tokens=50))
    assert resp.text == "hello"
    assert resp.provider == "testp"
    assert resp.usage.input_tokens == 11 and resp.usage.output_tokens == 3
    assert resp.finish_reason == "stop"
    req = route.calls[0].request
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = sent(route)
    assert body["model"] == "m-full"
    assert body["temperature"] == 0.1 and body["max_tokens"] == 50
    assert body["messages"] == [{"role": "user", "content": "hi"}]


@respx.mock
async def test_message_conversion_tool_history_and_name_quirks(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion()))
    msgs = [
        Message(role="user", content="do it", name="alice"),
        Message(role="assistant", tool_calls=[ToolCall(id="c1", name="click", arguments={"x": 1})]),
        Message(role="tool", content="ok", tool_call_id="c1"),
    ]
    await provider.generate("m-full", msgs)
    body = sent(route)
    assert "name" not in body["messages"][0]  # dropped by default (Groq rejects it)
    assert body["messages"][1]["tool_calls"][0]["function"] == {"name": "click", "arguments": '{"x": 1}'}
    assert body["messages"][1]["content"] is None
    assert body["messages"][2] == {"role": "tool", "content": "ok", "tool_call_id": "c1"}
    await provider.generate("m-name", msgs, GenerationParams(max_tokens=9))
    body = sent(route)
    assert body["messages"][0]["name"] == "alice"
    assert body["max_completion_tokens"] == 9 and "max_tokens" not in body


@respx.mock
async def test_unknown_model_is_capability_unsupported(provider: OpenAICompatibleProvider) -> None:
    with pytest.raises(CapabilityUnsupported):
        await provider.generate("nope", USER)
    with pytest.raises(CapabilityUnsupported):
        await provider.generate_with_tools("m-emb", USER, [])


@respx.mock
async def test_analyze_image_sends_base64_data_url(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion("a cat")))
    resp = await provider.analyze_image("m-full", "what?", ImagePart(data_b64="QUJD", media_type="image/jpeg"))
    assert resp.text == "a cat"
    content = sent(route)["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "what?"}
    assert content[1] == {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}
    with pytest.raises(CapabilityUnsupported):
        await provider.analyze_image("m-prompt", "x", ImagePart(data_b64="QUJD"))


async def test_message_with_text_parts(provider: OpenAICompatibleProvider) -> None:
    m = Message(role="user", content=[TextPart(text="a"), ImagePart(data_b64="Zg==")])
    out = provider._convert_message(m, {})
    assert out["content"][1]["image_url"]["url"] == "data:image/png;base64,Zg=="


# ------------------------------------------------------------------- tools
TOOLS = [{"type": "function", "function": {"name": "click", "parameters": {"type": "object"}}}]


@respx.mock
async def test_tool_calls_parsed_from_string_and_dict(provider: OpenAICompatibleProvider) -> None:
    calls = [
        {"id": "a", "type": "function", "function": {"name": "click", "arguments": '{"x": 3, "y": 4}'}},
        {"type": "function", "function": {"name": "type_text", "arguments": {"text": "hi"}}},
        {"id": "c", "type": "function", "function": {"name": "noop", "arguments": ""}},
    ]
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion(None, calls)))
    resp = await provider.generate_with_tools("m-full", USER, TOOLS, "required")
    assert [t.name for t in resp.tool_calls] == ["click", "type_text", "noop"]
    assert resp.tool_calls[0].arguments == {"x": 3, "y": 4}
    assert resp.tool_calls[0].raw_arguments == '{"x": 3, "y": 4}'
    assert resp.tool_calls[1].arguments == {"text": "hi"} and resp.tool_calls[1].id == "call_1"
    assert resp.tool_calls[2].arguments == {}
    assert resp.text == ""
    body = sent(route)
    assert body["tools"] == TOOLS and body["tool_choice"] == "required"


@respx.mock
async def test_tool_args_in_fence_are_recovered(provider: OpenAICompatibleProvider) -> None:
    calls = [{"id": "a", "function": {"name": "click", "arguments": '```json\n{"x": 1}\n```'}}]
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion(None, calls)))
    resp = await provider.generate_with_tools("m-full", USER, TOOLS)
    assert resp.tool_calls[0].arguments == {"x": 1}


@pytest.mark.parametrize("args", ['{"x": ', "[1, 2]", "42", "not json"])
@respx.mock
async def test_invalid_tool_args_raise_invalid_output(provider: OpenAICompatibleProvider, args: str) -> None:
    calls = [{"id": "a", "function": {"name": "click", "arguments": args}}]
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion(None, calls)))
    with pytest.raises(InvalidModelOutput):
        await provider.generate_with_tools("m-full", USER, TOOLS)


@respx.mock
async def test_tool_call_without_name_is_invalid(provider: OpenAICompatibleProvider) -> None:
    calls = [{"id": "a", "function": {"arguments": "{}"}}]
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion(None, calls)))
    with pytest.raises(InvalidModelOutput):
        await provider.generate_with_tools("m-full", USER, TOOLS)


@respx.mock
async def test_required_tool_choice_without_call_is_invalid(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion("I refuse")))
    with pytest.raises(InvalidModelOutput):
        await provider.generate_with_tools("m-full", USER, TOOLS, "required")
    resp = await provider.generate_with_tools("m-full", USER, TOOLS, "auto")
    assert resp.text == "I refuse" and resp.tool_calls == []


@respx.mock
async def test_bare_tools_normalized_and_quirks(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion()))
    bare = [{"name": "click", "description": "Click", "parameters": {"type": "object"}}]
    await provider.generate_with_tools("m-ollama", USER, bare)
    body = sent(route)
    assert body["tools"][0] == {
        "type": "function",
        "function": {"name": "click", "description": "Click", "parameters": {"type": "object"}},
    }
    assert "tool_choice" not in body
    await provider.generate_with_tools("m-or", USER, bare)
    assert sent(route)["provider"] == {"require_parameters": True}


def test_parse_tool_arguments_none() -> None:
    assert parse_tool_arguments(None, "t") == ({}, None)
    with pytest.raises(InvalidModelOutput):
        parse_tool_arguments(5, "t")


# -------------------------------------------------------------- structured
SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}


@respx.mock
async def test_structured_json_schema_mode(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion('{"a": 1}')))
    resp = await provider.generate_structured("m-full", USER, SCHEMA, "thing")
    assert resp.parsed == {"a": 1}
    body = sent(route)
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "thing", "schema": SCHEMA, "strict": False},
    }
    assert body["messages"] == [{"role": "user", "content": "hi"}]  # no emulation prompt
    assert "provider" not in body


@respx.mock
async def test_structured_json_object_mode_emulates_with_prompt(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=completion('Sure!\n```json\n{"a": 2}\n```'))
    )
    msgs = [Message(role="system", content="You are AURA."), *USER]
    resp = await provider.generate_structured("m-obj", msgs, SCHEMA)
    assert resp.parsed == {"a": 2}
    body = sent(route)
    assert body["response_format"] == {"type": "json_object"}
    system = body["messages"][0]["content"]
    assert system.startswith("You are AURA.") and "JSON" in system and '"required":["a"]' in system
    assert len(body["messages"]) == 2


@respx.mock
async def test_structured_prompt_mode_no_response_format(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, json=completion('<think>hmm</think>The answer: {"a": 3} done'))
    )
    resp = await provider.generate_structured("m-prompt", USER, SCHEMA)
    assert resp.parsed == {"a": 3}
    body = sent(route)
    assert "response_format" not in body
    assert body["messages"][0]["role"] == "system"


@respx.mock
async def test_structured_cohere_and_openrouter_shapes(provider: OpenAICompatibleProvider) -> None:
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion('{"a": 1}')))
    await provider.generate_structured("m-cohere", USER, SCHEMA)
    assert sent(route)["response_format"] == {"type": "json_object", "schema": SCHEMA}
    await provider.generate_structured("m-or", USER, SCHEMA)
    body = sent(route)
    assert body["provider"] == {"require_parameters": True}
    assert body["response_format"]["type"] == "json_schema"


@respx.mock
async def test_structured_unparseable_output_carries_raw_text(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion("no json here")))
    with pytest.raises(InvalidModelOutput) as ei:
        await provider.generate_structured("m-full", USER, SCHEMA)
    assert ei.value.details["raw_output"] == "no json here"
    assert ei.value.details["input_tokens"] == 11


# ----------------------------------------------------------------- stream
@respx.mock
async def test_stream_sse(provider: OpenAICompatibleProvider) -> None:
    chunks = [
        {"choices": [{"delta": {"role": "assistant"}}]},
        {"choices": [{"delta": {"content": "Hel"}}]},
        {"choices": [{"delta": {"content": "lo"}}]},
    ]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + ": keepalive\n\ndata: [DONE]\n\n"
    route = respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})
    )
    pieces = [p async for p in provider.generate_stream("m-full", USER)]
    assert pieces == ["Hel", "lo"]
    assert sent(route)["stream"] is True


@respx.mock
async def test_stream_error_status_mapped(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(429, headers={"retry-after": "3"}))
    with pytest.raises(RateLimited) as ei:
        _ = [p async for p in provider.generate_stream("m-full", USER)]
    assert ei.value.retry_after_s == 3.0


# ------------------------------------------------------------- embeddings
@respx.mock
async def test_embed_batches_and_orders(provider: OpenAICompatibleProvider) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["input"]
        data = [{"index": i, "embedding": [float(len(t)), 0.5]} for i, t in enumerate(inputs)]
        return httpx.Response(200, json={"data": list(reversed(data))})

    route = respx.post(f"{BASE}/embeddings").mock(side_effect=handler)
    vecs = await provider.embed("m-emb", ["a", "bb", "ccc"])
    assert vecs == [[1.0, 0.5], [2.0, 0.5], [3.0, 0.5]]
    assert route.call_count == 2  # embed_batch_size=2
    assert await provider.embed("m-emb", []) == []
    with pytest.raises(CapabilityUnsupported):
        await provider.embed("m-full", ["x"])


@respx.mock
async def test_embed_count_mismatch_invalid(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/embeddings").mock(return_value=httpx.Response(200, json={"data": []}))
    with pytest.raises(InvalidModelOutput):
        await provider.embed("m-emb", ["a"])


# ----------------------------------------------------------------- health
@respx.mock
async def test_health_check_lists_models(provider: OpenAICompatibleProvider) -> None:
    respx.get(f"{BASE}/models").mock(return_value=httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}]}))
    ok, detail = await provider.health_check()
    assert ok and "2 models" in detail


@respx.mock
async def test_health_check_auth_failure(provider: OpenAICompatibleProvider) -> None:
    respx.get(f"{BASE}/models").mock(return_value=httpx.Response(401, json={"error": {"message": f"bad key {KEY}"}}))
    ok, detail = await provider.health_check()
    assert not ok and "llm_auth_failed" in detail and KEY not in detail


@respx.mock
async def test_health_check_probe_completion_when_no_path() -> None:
    p = OpenAICompatibleProvider("testp", BASE, SecretStr(KEY), MODELS, health_path=None)
    route = respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json=completion("p")))
    ok, _ = await p.health_check()
    assert ok and sent(route)["max_tokens"] == 1
    await p.aclose()


# ---------------------------------------------------------- error mapping
ERROR_CASES: list[tuple[int, dict[str, str], Any, type[LLMError], str]] = [
    (401, {}, {"error": {"message": "invalid api key"}}, AuthenticationFailed, "llm_auth_failed"),
    (403, {}, {"error": {"message": "FREE_TIER_VERIFICATION_REQUIRED"}}, AuthenticationFailed, "llm_auth_failed"),
    (402, {}, {"error": {"code": 2314, "message": "payment required"}}, BillingRequired, "billing_required"),
    (429, {"retry-after": "7"}, {"error": {"message": "slow down"}}, RateLimited, "llm_rate_limited"),
    (500, {}, {"error": {"message": "boom"}}, ProviderUnavailable, "llm_provider_unavailable"),
    (503, {}, "upstream unavailable", ProviderUnavailable, "llm_provider_unavailable"),
    (
        400,
        {},
        {"error": {"message": "This model's maximum context length is 8192 tokens"}},
        ContextOverflow,
        "llm_context_overflow",
    ),
    (413, {}, {"error": {"message": "payload too large"}}, ContextOverflow, "llm_context_overflow"),
    (400, {}, {"error": {"message": "unsupported parameter logprobs"}}, LLMError, "llm_error"),
    (404, {}, {"error": {"message": "model not found"}}, LLMError, "llm_error"),
]


@pytest.mark.parametrize(("status", "headers", "body", "exc_type", "code"), ERROR_CASES)
@respx.mock
async def test_error_mapping(
    provider: OpenAICompatibleProvider,
    status: int,
    headers: dict[str, str],
    body: Any,
    exc_type: type[LLMError],
    code: str,
) -> None:
    kwargs: dict[str, Any] = {"json": body} if isinstance(body, dict) else {"text": body}
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(status, headers=headers, **kwargs))
    with pytest.raises(exc_type) as ei:
        await provider.generate("m-full", USER)
    exc = ei.value
    assert type(exc) is exc_type
    assert exc.code == code
    assert exc.details["status_code"] == status
    if status == 429:
        assert isinstance(exc, RateLimited) and exc.retry_after_s == 7.0
    if status == 402:
        assert exc.retryable is False and isinstance(exc, LLMError)
    _assert_no_secret(exc)


@respx.mock
async def test_timeout_maps_to_llm_timeout(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(side_effect=httpx.ReadTimeout("timed out"))
    with pytest.raises(LLMTimeout) as ei:
        await provider.generate("m-full", USER)
    _assert_no_secret(ei.value)


@respx.mock
async def test_connect_error_maps_to_unavailable(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(ProviderUnavailable) as ei:
        await provider.generate("m-full", USER)
    _assert_no_secret(ei.value)


@respx.mock
async def test_non_json_success_is_unavailable(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(ProviderUnavailable):
        await provider.generate("m-full", USER)


@respx.mock
async def test_no_choices_is_invalid_output(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(return_value=httpx.Response(200, json={"choices": []}))
    with pytest.raises(InvalidModelOutput):
        await provider.generate("m-full", USER)


def _assert_no_secret(exc: BaseException) -> None:
    rendered = [
        str(exc),
        repr(exc),
        json.dumps(getattr(exc, "details", {}), default=str),
        "".join(traceback.format_exception(exc)),
    ]
    for text in rendered:
        assert KEY not in text
        assert "Bearer sk-" not in text


@respx.mock
async def test_key_echoed_by_server_is_redacted(provider: OpenAICompatibleProvider) -> None:
    respx.post(f"{BASE}/chat/completions").mock(
        return_value=httpx.Response(400, json={"error": {"message": f"bad header Authorization: Bearer {KEY}"}})
    )
    with pytest.raises(LLMError) as ei:
        await provider.generate("m-full", USER)
    _assert_no_secret(ei.value)


def test_provider_repr_has_no_key(provider: OpenAICompatibleProvider) -> None:
    assert KEY not in repr(provider) and KEY not in str(vars(provider).get("name"))


def test_parse_retry_after_variants() -> None:
    assert parse_retry_after({"retry-after": "2.5"}) == 2.5
    assert parse_retry_after({}) is None
    gemini_body = {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "31s"}]}}
    assert parse_retry_after({}, gemini_body) == 31.0
    assert parse_retry_after({"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}) == 0.0  # past date


# ------------------------------------------------------- concrete providers
@respx.mock
async def test_openrouter_headers_and_base_url() -> None:
    p = OpenRouterProvider(SecretStr(KEY), [mi("x")])
    route = respx.post("https://openrouter.ai/api/v1/chat/completions").mock(
        return_value=httpx.Response(200, json=completion())
    )
    await p.generate("x", USER)
    h = route.calls[0].request.headers
    assert h["http-referer"] == "AURA" and h["x-title"] == "AURA"
    respx.get("https://openrouter.ai/api/v1/key").mock(return_value=httpx.Response(200, json={"data": {}}))
    assert (await p.health_check())[0]
    await p.aclose()


@respx.mock
async def test_gemini_compat_endpoint() -> None:
    p = GeminiProvider(SecretStr(KEY), [mi("gemini-x")])
    route = respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(200, json=completion())
    )
    await p.generate("gemini-x", USER)
    assert route.called
    await p.aclose()


@respx.mock
async def test_ollama_no_key_placeholder_and_url_normalization() -> None:
    p = OllamaProvider(None, [mi("gemma")], base_url="http://localhost:11434/")
    route = respx.post("http://localhost:11434/v1/chat/completions").mock(
        return_value=httpx.Response(200, json=completion())
    )
    await p.generate("gemma", USER)
    assert route.calls[0].request.headers["authorization"] == "Bearer ollama"
    await p.aclose()


@respx.mock
async def test_cohere_native_embed() -> None:
    emb = ModelInfo(
        id="embed-v5.0-fast",
        provider="cohere",
        capabilities=frozenset({Capability.EMBEDDINGS}),
        embedding_dim=4,
        quirks={"input_type": "search_query"},
    )
    p = CohereProvider(SecretStr(KEY), [emb])
    route = respx.post("https://api.cohere.com/v2/embed").mock(
        return_value=httpx.Response(200, json={"embeddings": {"float": [[0.1, 0.2, 0.3, 0.4]]}})
    )
    vecs = await p.embed("embed-v5.0-fast", ["hello"])
    assert vecs == [[0.1, 0.2, 0.3, 0.4]]
    body = sent(route)
    assert body == {
        "model": "embed-v5.0-fast",
        "input_type": "search_query",
        "texts": ["hello"],
        "embedding_types": ["float"],
        "output_dimension": 4,
    }
    assert route.calls[0].request.headers["authorization"] == f"Bearer {KEY}"
    await p.aclose()
