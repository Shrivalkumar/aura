"""Generic adapter for OpenAI-compatible ``/chat/completions`` APIs (httpx only).

Per-model behaviour is driven by ``ModelInfo.quirks``:

- ``structured_mode``: ``"json_schema"`` | ``"json_object"`` | ``"prompt"``. Defaults to
  ``json_schema`` when the model has the STRUCTURED capability, else ``prompt``.
  ``json_object`` and ``prompt`` put the schema in the system prompt and parse JSON
  from the reply (including from ```json fences).
- ``strict_json_schema``: send ``strict: true`` in the json_schema wrapper (default false).
- ``no_tools_with_response_format``: the model rejects ``tools`` + ``response_format`` in one
  call. This adapter never combines them (tool calls and structured output are separate
  operations), so the quirk is informational; callers must use two calls.
- ``require_parameters``: add OpenRouter's ``provider.require_parameters=true`` whenever
  ``tools`` or ``response_format`` is sent.
- ``cohere_response_format``: send Cohere's ``{"type":"json_object","schema":...}`` shape.
- ``no_tool_choice``: omit ``tool_choice`` (Ollama /v1 does not support it).
- ``send_message_name``: forward ``messages[].name`` (dropped by default; Groq rejects it).
- ``max_tokens_field``: name of the max-tokens parameter (default ``max_tokens``).
- ``embed_batch_size``: max inputs per embeddings request (default 100).
"""

from __future__ import annotations

import email.utils
import json
import re
import time
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from pydantic import SecretStr

from app.core.errors import (
    AuthenticationFailed,
    BillingRequired,
    ContextOverflow,
    InvalidModelOutput,
    LLMCapabilityUnsupported,
    LLMError,
    LLMTimeout,
    ProviderUnavailable,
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
    TextPart,
    ToolCall,
    Usage,
)
from app.llm.structured import extract_json, schema_instruction, with_system_instruction
from app.observability.logging import get_logger, redact_text, register_secret

log = get_logger("aura.llm.provider")

_CONTEXT_RE = re.compile(
    r"context[ _-]?length|context[ _-]?window|maximum context|too many tokens|token limit|"
    r"prompt is too long|input is too long|reduce the length|maximum.{0,20}tokens",
    re.IGNORECASE,
)
_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*s\s*$")
_MAX_ERROR_SNIPPET = 400


def _now_ms() -> float:
    return time.perf_counter() * 1000.0


def parse_retry_after(headers: Mapping[str, str], body: Any = None) -> float | None:
    """Seconds to wait from ``retry-after`` (seconds or HTTP date) or a Google RetryInfo body."""
    raw = headers.get("retry-after")
    if raw:
        raw = raw.strip()
        try:
            return max(0.0, float(raw))
        except ValueError:
            try:
                dt = email.utils.parsedate_to_datetime(raw)
                return max(0.0, (dt - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError):
                pass
    if isinstance(body, dict):
        err = body.get("error")
        details = err.get("details") if isinstance(err, dict) else None
        if isinstance(details, list):
            for d in details:
                if isinstance(d, dict) and isinstance(d.get("retryDelay"), str):
                    m = _DURATION_RE.match(d["retryDelay"])
                    if m:
                        return float(m.group(1))
    return None


def _error_message_from_body(body: Any, text: str) -> str:
    msg: Any = None
    if isinstance(body, dict):
        err = body.get("error", body.get("message"))
        if isinstance(err, dict):
            msg = err.get("message") or err.get("msg") or json.dumps(err)[:_MAX_ERROR_SNIPPET]
        elif err is not None:
            msg = str(err)
        elif "detail" in body:
            msg = str(body["detail"])
    if not msg:
        msg = text
    msg = redact_text(str(msg)).strip()
    return msg[:_MAX_ERROR_SNIPPET] + ("..." if len(msg) > _MAX_ERROR_SNIPPET else "")


def map_http_error(provider: str, status: int, headers: Mapping[str, str], text: str, model: str | None) -> LLMError:
    """Translate an HTTP error response into an ``LLMError`` subclass. Never includes secrets."""
    try:
        body: Any = json.loads(text) if text else None
    except (json.JSONDecodeError, ValueError):
        body = None
    detail = _error_message_from_body(body, text)
    where = f"{provider}/{model}" if model else provider
    details: dict[str, Any] = {"provider": provider, "status_code": status}
    if model:
        details["model"] = model
    if status in (401, 403):
        return AuthenticationFailed(f"{where}: authentication failed (HTTP {status}): {detail}", details=details)
    if status == 402:
        return BillingRequired(
            f"{where}: billing required (HTTP 402) - the account needs credits or pay-as-you-go: {detail}",
            details=details,
        )
    if status == 429:
        retry_after = parse_retry_after(headers, body)
        details["retry_after_s"] = retry_after
        return RateLimited(f"{where}: rate limited (HTTP 429): {detail}", retry_after_s=retry_after, details=details)
    if status >= 500:
        return ProviderUnavailable(f"{where}: provider error (HTTP {status}): {detail}", details=details)
    if status == 413 or (status == 400 and _CONTEXT_RE.search(detail or "")):
        return ContextOverflow(f"{where}: input exceeds the model context (HTTP {status}): {detail}", details=details)
    if status == 404:
        return LLMError(f"{where}: not found (HTTP 404) - check the model id: {detail}", details=details)
    return LLMError(f"{where}: request rejected (HTTP {status}): {detail}", details=details)


def parse_tool_arguments(raw: Any, tool_name: str) -> tuple[dict[str, Any], str | None]:
    """Parse tool-call arguments (JSON string or dict) into a dict."""
    if raw is None:
        return {}, None
    if isinstance(raw, dict):
        return raw, json.dumps(raw)
    if not isinstance(raw, str):
        raise InvalidModelOutput(f"tool call '{tool_name}' has non-string arguments of type {type(raw).__name__}")
    text = raw.strip()
    if not text:
        return {}, raw
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        try:
            value = extract_json(text)
        except InvalidModelOutput:
            raise InvalidModelOutput(
                f"tool call '{tool_name}' has invalid JSON arguments",
                details={"raw_arguments": redact_text(text[:_MAX_ERROR_SNIPPET])},
            ) from None
    if not isinstance(value, dict):
        raise InvalidModelOutput(f"tool call '{tool_name}' arguments must be a JSON object, got {type(value).__name__}")
    return value, raw


def _image_url(part: ImagePart) -> str:
    return f"data:{part.media_type};base64,{part.data_b64}"


def normalize_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Accept OpenAI-shaped tools or bare ``{name, description, parameters}`` dicts."""
    out: list[dict[str, Any]] = []
    for t in tools:
        if t.get("type") == "function" and isinstance(t.get("function"), dict):
            out.append(t)
        elif "name" in t:
            fn: dict[str, Any] = {"name": t["name"], "parameters": t.get("parameters") or t.get("input_schema") or {}}
            if t.get("description"):
                fn["description"] = t["description"]
            out.append({"type": "function", "function": fn})
        else:
            raise LLMCapabilityUnsupported(f"unrecognized tool definition: keys={sorted(t)}")
    return out


class OpenAICompatibleProvider(LLMProvider):
    """Adapter for any OpenAI-compatible chat completions API."""

    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: SecretStr | None,
        models: list[ModelInfo],
        timeout: float = 90.0,
        extra_headers: dict[str, str] | None = None,
        *,
        health_path: str | None = "/models",
        placeholder_key: str | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout
        self.health_path = health_path
        self._models = list(models)
        self._has_key = api_key is not None
        headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
        if extra_headers:
            headers.update(extra_headers)
        if api_key is not None:
            key = api_key.get_secret_value()
            register_secret(key)
            headers["Authorization"] = f"Bearer {key}"
        elif placeholder_key:
            headers["Authorization"] = f"Bearer {placeholder_key}"
        self._client = httpx.AsyncClient(base_url=self.base_url, headers=headers, timeout=timeout)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self.name!r}, base_url={self.base_url!r}, models={len(self._models)})"

    # ------------------------------------------------------------------ helpers
    def models(self) -> list[ModelInfo]:
        return list(self._models)

    def _quirks(self, model: str) -> dict[str, Any]:
        try:
            return self.model_info(model).quirks
        except LLMCapabilityUnsupported:
            return {}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
        model: str | None = None,
    ) -> Any:
        try:
            resp = await self._client.request(method, path, json=json_body, timeout=timeout or self.timeout)
        except httpx.TimeoutException as exc:
            raise LLMTimeout(
                f"{self.name}: request timed out after {timeout or self.timeout:.0f}s ({type(exc).__name__})",
                details={"provider": self.name, "model": model},
            ) from None
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(
                f"{self.name}: connection failed ({type(exc).__name__}: {redact_text(str(exc))[:200]})",
                details={"provider": self.name, "model": model},
            ) from None
        if resp.status_code >= 400:
            raise map_http_error(self.name, resp.status_code, resp.headers, resp.text, model)
        try:
            return resp.json()
        except (json.JSONDecodeError, ValueError):
            raise ProviderUnavailable(
                f"{self.name}: non-JSON response (HTTP {resp.status_code})",
                details={"provider": self.name, "model": model},
            ) from None

    def _convert_message(self, m: Message, quirks: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {"role": m.role}
        if isinstance(m.content, str):
            out["content"] = m.content
        else:
            parts: list[dict[str, Any]] = []
            for p in m.content:
                if isinstance(p, TextPart):
                    parts.append({"type": "text", "text": p.text})
                else:
                    parts.append({"type": "image_url", "image_url": {"url": _image_url(p)}})
            out["content"] = parts
        if m.role == "assistant" and m.tool_calls:
            out["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": tc.raw_arguments or json.dumps(tc.arguments)},
                }
                for tc in m.tool_calls
            ]
            if not out["content"]:
                out["content"] = None
        if m.role == "tool" and m.tool_call_id:
            out["tool_call_id"] = m.tool_call_id
        if m.name and quirks.get("send_message_name"):
            out["name"] = m.name
        return out

    def _base_payload(self, model: str, messages: list[Message], params: GenerationParams | None) -> dict[str, Any]:
        quirks = self._quirks(model)
        p = params or GenerationParams()
        payload: dict[str, Any] = {"model": model, "messages": [self._convert_message(m, quirks) for m in messages]}
        if p.temperature is not None:
            payload["temperature"] = p.temperature
        if p.max_tokens is not None:
            payload[str(quirks.get("max_tokens_field", "max_tokens"))] = p.max_tokens
        extra = quirks.get("extra_body")
        if isinstance(extra, dict):
            # Catalog-configured provider parameters (e.g. Gemini reasoning_effort). Never overrides core fields.
            for k, v in extra.items():
                if k not in ("model", "messages"):
                    payload.setdefault(str(k), v)
        return payload

    def _parse_completion(self, model: str, data: Any, started_ms: float) -> LLMResponse:
        if not isinstance(data, dict):
            raise InvalidModelOutput(f"{self.name}/{model}: unexpected response shape")
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise InvalidModelOutput(f"{self.name}/{model}: response has no choices")
        choice = choices[0] if isinstance(choices[0], dict) else {}
        msg = choice.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            text = "".join(
                str(c.get("text", "")) for c in content if isinstance(c, dict) and c.get("type") in ("text", None)
            )
        else:
            text = content or ""
        tool_calls: list[ToolCall] = []
        for i, tc in enumerate(msg.get("tool_calls") or []):
            if not isinstance(tc, dict):
                raise InvalidModelOutput(f"{self.name}/{model}: malformed tool call")
            fn = tc.get("function") or {}
            name = fn.get("name")
            if not name or not isinstance(name, str):
                raise InvalidModelOutput(f"{self.name}/{model}: tool call without a function name")
            args, raw = parse_tool_arguments(fn.get("arguments"), name)
            tool_calls.append(
                ToolCall(id=str(tc.get("id") or f"call_{i}"), name=name, arguments=args, raw_arguments=raw)
            )
        usage_raw = data.get("usage") or {}
        usage = Usage(
            input_tokens=usage_raw.get("prompt_tokens", usage_raw.get("input_tokens")),
            output_tokens=usage_raw.get("completion_tokens", usage_raw.get("output_tokens")),
        )
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            usage=usage,
            model=str(data.get("model") or model),
            provider=self.name,
            finish_reason=choice.get("finish_reason"),
            duration_ms=round(_now_ms() - started_ms, 2),
        )

    async def _complete(self, model: str, payload: dict[str, Any], params: GenerationParams | None) -> LLMResponse:
        started = _now_ms()
        timeout = params.timeout_s if params and params.timeout_s else None
        data = await self._request("POST", "chat/completions", json_body=payload, timeout=timeout, model=model)
        return self._parse_completion(model, data, started)

    # ------------------------------------------------------------- operations
    async def generate(
        self, model: str, messages: list[Message], params: GenerationParams | None = None
    ) -> LLMResponse:
        self.require(model, Capability.CHAT)
        return await self._complete(model, self._base_payload(model, messages, params), params)

    def structured_mode(self, model: str) -> str:
        info = self.model_info(model)
        default = "json_schema" if Capability.STRUCTURED in info.capabilities else "prompt"
        mode = str(info.quirks.get("structured_mode", default))
        if mode not in ("json_schema", "json_object", "prompt"):
            mode = default
        return mode

    def _response_format(self, model: str, schema: dict[str, Any], schema_name: str) -> dict[str, Any] | None:
        quirks = self._quirks(model)
        mode = self.structured_mode(model)
        if mode == "prompt":
            return None
        if quirks.get("cohere_response_format"):
            return {"type": "json_object", "schema": schema}
        if mode == "json_object":
            return {"type": "json_object"}
        return {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "schema": schema, "strict": bool(quirks.get("strict_json_schema"))},
        }

    async def generate_structured(
        self,
        model: str,
        messages: list[Message],
        schema: dict[str, Any],
        schema_name: str = "output",
        params: GenerationParams | None = None,
    ) -> LLMResponse:
        self.require(model, Capability.CHAT)
        quirks = self._quirks(model)
        response_format = self._response_format(model, schema, schema_name)
        native_schema = response_format is not None and response_format.get("type") == "json_schema"
        msgs = messages if native_schema else with_system_instruction(messages, schema_instruction(schema, schema_name))
        payload = self._base_payload(model, msgs, params)
        if response_format is not None:
            payload["response_format"] = response_format
            if quirks.get("require_parameters"):
                payload["provider"] = {"require_parameters": True}
        resp = await self._complete(model, payload, params)
        try:
            resp.parsed = extract_json(resp.text)
        except InvalidModelOutput as exc:
            exc.details.update(
                {
                    "provider": self.name,
                    "model": model,
                    "raw_output": redact_text(resp.text[:4000]),
                    "input_tokens": resp.usage.input_tokens,
                    "output_tokens": resp.usage.output_tokens,
                }
            )
            raise
        return resp

    async def generate_with_tools(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]],
        tool_choice: Literal["auto", "required", "none"] = "auto",
        params: GenerationParams | None = None,
    ) -> LLMResponse:
        self.require(model, Capability.TOOLS)
        quirks = self._quirks(model)
        payload = self._base_payload(model, messages, params)
        payload["tools"] = normalize_tools(tools)
        if not quirks.get("no_tool_choice"):
            payload["tool_choice"] = tool_choice
        if quirks.get("require_parameters"):
            payload["provider"] = {"require_parameters": True}
        resp = await self._complete(model, payload, params)
        if tool_choice == "required" and not resp.tool_calls:
            raise InvalidModelOutput(
                f"{self.name}/{model}: a tool call was required but the model returned none",
                details={"provider": self.name, "model": model},
            )
        return resp

    async def generate_stream(
        self, model: str, messages: list[Message], params: GenerationParams | None = None
    ) -> AsyncIterator[str]:
        self.require(model, Capability.STREAM)
        payload = self._base_payload(model, messages, params)
        payload["stream"] = True
        timeout = params.timeout_s if params and params.timeout_s else self.timeout
        try:
            async with self._client.stream("POST", "chat/completions", json=payload, timeout=timeout) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", "replace")
                    raise map_http_error(self.name, resp.status_code, resp.headers, body, model)
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except (json.JSONDecodeError, ValueError):
                        continue
                    if isinstance(chunk, dict) and chunk.get("error"):
                        raise ProviderUnavailable(
                            f"{self.name}/{model}: stream error: {_error_message_from_body(chunk, data)}"
                        )
                    for choice in chunk.get("choices") or []:
                        delta = (choice or {}).get("delta") or {}
                        piece = delta.get("content")
                        if isinstance(piece, str) and piece:
                            yield piece
        except httpx.TimeoutException as exc:
            raise LLMTimeout(f"{self.name}: stream timed out ({type(exc).__name__})") from None
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(
                f"{self.name}: stream connection failed ({type(exc).__name__}: {redact_text(str(exc))[:200]})"
            ) from None

    async def analyze_image(
        self, model: str, prompt: str, image: ImagePart, params: GenerationParams | None = None
    ) -> LLMResponse:
        self.require(model, Capability.VISION)
        msg = Message(role="user", content=[TextPart(text=prompt), image])
        return await self._complete(model, self._base_payload(model, [msg], params), params)

    async def embed(
        self, model: str, texts: list[str], *, input_type: EmbedInputType | None = None
    ) -> list[list[float]]:
        # The OpenAI /embeddings contract has no input-type field: ``input_type`` is ignored here.
        info = self.require(model, Capability.EMBEDDINGS)
        if not texts:
            return []
        batch = max(1, int(info.quirks.get("embed_batch_size", 100)))
        vectors: list[list[float]] = []
        for start in range(0, len(texts), batch):
            chunk = texts[start : start + batch]
            data = await self._request("POST", "embeddings", json_body={"model": model, "input": chunk}, model=model)
            vectors.extend(self._parse_embeddings(model, data, len(chunk)))
        return vectors

    def _parse_embeddings(self, model: str, data: Any, expected: int) -> list[list[float]]:
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise InvalidModelOutput(f"{self.name}/{model}: embeddings response has no data")
        ordered = sorted(
            (i for i in items if isinstance(i, dict)), key=lambda i: i.get("index", 0) if isinstance(i, dict) else 0
        )
        out = [i.get("embedding") for i in ordered]
        if len(out) != expected or not all(isinstance(v, list) and v for v in out):
            raise InvalidModelOutput(f"{self.name}/{model}: expected {expected} embeddings, got {len(out)} valid")
        return [[float(x) for x in v] for v in out if isinstance(v, list)]

    async def health_check(self) -> tuple[bool, str]:
        """Cheap liveness/auth check. Prefers a model-list GET (no generation quota)."""
        try:
            if self.health_path:
                data = await self._request("GET", self.health_path, timeout=min(self.timeout, 15.0))
                count = len(data["data"]) if isinstance(data, dict) and isinstance(data.get("data"), list) else None
                return True, f"ok ({count} models listed)" if count is not None else "ok"
            chat = next((m for m in self._models if Capability.CHAT in m.capabilities), None)
            if chat is None:
                return False, "no chat model configured for a health probe"
            await self.generate(
                chat.id, [Message(role="user", content="ping")], GenerationParams(max_tokens=1, timeout_s=15.0)
            )
            return True, f"ok (probe completion on {chat.id})"
        except LLMError as exc:
            return False, f"{exc.code}: {redact_text(exc.message)}"
