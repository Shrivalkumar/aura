"""``embed(..., input_type=...)``: request bodies per provider, router passthrough, RouterEmbedder."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.llm.base import Capability, ModelInfo
from app.llm.providers import CohereProvider, GeminiProvider, OpenAICompatibleProvider
from app.llm.providers.gemini import DEFAULT_BASE_URL as GEMINI_COMPAT
from app.llm.providers.gemini import DEFAULT_NATIVE_BASE_URL as GEMINI_NATIVE
from app.services.container import RouterEmbedder
from tests.unit.test_llm_router import FakeProvider, Harness, make_catalog

KEY = "gm-test-SUPERSECRET-0123456789"
EMB = frozenset({Capability.EMBEDDINGS})
COMPAT_URL = GEMINI_COMPAT.rstrip("/") + "/embeddings"


def emb_model(mid: str, provider: str, dim: int | None = None, **quirks: Any) -> ModelInfo:
    return ModelInfo(id=mid, provider=provider, capabilities=EMB, embedding_dim=dim, quirks=quirks)


def body(route: respx.Route, i: int = 0) -> Any:
    return json.loads(route.calls[i].request.content)


def compat_reply(request: httpx.Request) -> httpx.Response:
    n = len(json.loads(request.content)["input"])
    return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.5, float(i)]} for i in range(n)]})


@pytest.fixture
async def gemini() -> Any:
    p = GeminiProvider(
        SecretStr(KEY),
        [
            emb_model("gemini-embedding-2", "gemini", 3072, embed_task_mode="prefix"),
            emb_model("gemini-embedding-001", "gemini", 8, embed_task_mode="task_type"),
            emb_model("plain-embed", "gemini"),
        ],
    )
    yield p
    await p.aclose()


# ------------------------------------------------------------------ gemini
@respx.mock
async def test_gemini_prefix_mode_query_and_document(gemini: GeminiProvider) -> None:
    route = respx.post(COMPAT_URL).mock(side_effect=compat_reply)
    await gemini.embed("gemini-embedding-2", ["capital of France?"], input_type="query")
    await gemini.embed("gemini-embedding-2", ["Paris is the capital."], input_type="document")
    assert body(route, 0) == {
        "model": "gemini-embedding-2",
        "input": ["task: search result | query: capital of France?"],
    }
    assert body(route, 1)["input"] == ["title: none | text: Paris is the capital."]


@respx.mock
async def test_gemini_task_type_mode_uses_native_batch_route(gemini: GeminiProvider) -> None:
    url = f"{GEMINI_NATIVE}/models/gemini-embedding-001:batchEmbedContents"

    def native_reply(request: httpx.Request) -> httpx.Response:
        n = len(json.loads(request.content)["requests"])
        return httpx.Response(200, json={"embeddings": [{"values": [float(i), 0.5]} for i in range(n)]})

    route = respx.post(url).mock(side_effect=native_reply)
    vecs = await gemini.embed("gemini-embedding-001", ["q1", "q2"], input_type="query")
    assert vecs == [[0.0, 0.5], [1.0, 0.5]]
    assert body(route) == {
        "requests": [
            {
                "model": "models/gemini-embedding-001",
                "content": {"parts": [{"text": t}]},
                "taskType": "RETRIEVAL_QUERY",
                "outputDimensionality": 8,
            }
            for t in ("q1", "q2")
        ]
    }
    headers = route.calls[0].request.headers
    assert headers["x-goog-api-key"] == KEY
    assert "authorization" not in headers  # native API: API key header, never a Bearer token

    await gemini.embed("gemini-embedding-001", ["doc"], input_type="document")
    assert body(route, 1)["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"


@respx.mock
async def test_gemini_native_errors_are_mapped(gemini: GeminiProvider) -> None:
    from app.core.errors import InvalidModelOutput, RateLimited

    url = f"{GEMINI_NATIVE}/models/gemini-embedding-001:batchEmbedContents"
    respx.post(url).mock(return_value=httpx.Response(429, json={"error": {"message": "quota"}}))
    with pytest.raises(RateLimited):
        await gemini.embed("gemini-embedding-001", ["x"], input_type="query")
    respx.post(url).mock(return_value=httpx.Response(200, json={"embeddings": []}))
    with pytest.raises(InvalidModelOutput):
        await gemini.embed("gemini-embedding-001", ["x"], input_type="query")


@respx.mock
@pytest.mark.parametrize("model_id", ["gemini-embedding-2", "gemini-embedding-001", "plain-embed"])
async def test_gemini_no_input_type_keeps_compat_route(gemini: GeminiProvider, model_id: str) -> None:
    route = respx.post(COMPAT_URL).mock(side_effect=compat_reply)
    await gemini.embed(model_id, ["hello"])
    assert body(route) == {"model": model_id, "input": ["hello"]}


@respx.mock
async def test_gemini_model_without_task_mode_ignores_input_type(gemini: GeminiProvider) -> None:
    route = respx.post(COMPAT_URL).mock(side_effect=compat_reply)
    await gemini.embed("plain-embed", ["hello"], input_type="query")
    assert body(route) == {"model": "plain-embed", "input": ["hello"]}


def test_catalog_declares_gemini_task_modes() -> None:
    from app.llm.registry import load_catalog

    infos = {m.id: m for m in load_catalog(None).model_infos("gemini")}
    assert infos["gemini-embedding-2"].quirks["embed_task_mode"] == "prefix"
    assert infos["gemini-embedding-001"].quirks["embed_task_mode"] == "task_type"


# ------------------------------------------------------------------ cohere
@respx.mock
@pytest.mark.parametrize(
    ("input_type", "expected"),
    [("query", "search_query"), ("document", "search_document"), (None, "search_document")],
)
async def test_cohere_input_type_mapping(input_type: Any, expected: str) -> None:
    p = CohereProvider(SecretStr(KEY), [emb_model("embed-v5.0-fast", "cohere", 2, input_type="search_document")])
    route = respx.post("https://api.cohere.com/v2/embed").mock(
        return_value=httpx.Response(200, json={"embeddings": {"float": [[0.1, 0.2]]}})
    )
    if input_type is None:
        await p.embed("embed-v5.0-fast", ["hi"])
    else:
        await p.embed("embed-v5.0-fast", ["hi"], input_type=input_type)
    assert body(route)["input_type"] == expected
    await p.aclose()


# ------------------------------------------------------------------ others ignore it
@respx.mock
async def test_openai_compatible_ignores_input_type() -> None:
    p = OpenAICompatibleProvider("testp", "https://api.test/v1", SecretStr(KEY), [emb_model("e", "testp")])
    route = respx.post("https://api.test/v1/embeddings").mock(side_effect=compat_reply)
    await p.embed("e", ["a"], input_type="query")
    assert body(route) == {"model": "e", "input": ["a"]}
    await p.aclose()


# ------------------------------------------------------------------ router + RouterEmbedder
@respx.mock
async def test_router_and_router_embedder_forward_input_type(gemini: GeminiProvider) -> None:
    route = respx.post(COMPAT_URL).mock(side_effect=compat_reply)
    h = Harness([gemini], make_catalog({"embeddings": [("gemini", "gemini-embedding-2")]}))  # type: ignore[list-item]
    vectors, model_id = await h.router.embed(["q"], input_type="query")
    assert model_id == "gemini-embedding-2" and len(vectors) == 1
    assert body(route, 0)["input"] == ["task: search result | query: q"]

    embedder = RouterEmbedder(h.router)
    await embedder.embed(["d"], input_type="document")
    assert body(route, 1)["input"] == ["title: none | text: d"]
    await embedder.embed(["plain"])  # memory's current call shape: unchanged behaviour
    assert body(route, 2)["input"] == ["plain"]


async def test_router_without_input_type_supports_legacy_adapters() -> None:
    """Adapters whose ``embed`` predates the kwarg still work when no input_type is given."""
    legacy = FakeProvider("e", [emb_model("emb-1", "e")])
    h = Harness([legacy], make_catalog({"embeddings": [("e", "emb-1")]}))
    vectors, _ = await h.router.embed(["a"])
    assert vectors == [[0.1, 0.2]]
