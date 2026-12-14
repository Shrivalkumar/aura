"""Catalog loading/merging and ProviderRegistry tests."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from app.config.settings import Settings
from app.core.errors import ConfigurationError, NotFoundError, ProviderNotConfigured
from app.llm.base import Capability, Purpose
from app.llm.providers import PROVIDER_ENV_VARS
from app.llm.registry import ProviderRegistry, build_provider_registry, deep_merge, load_catalog
from app.llm.router import LLMRouter

GEMINI_KEY = "AIzaTESTTESTTESTTESTTESTTESTTESTTEST99"
GROQ_KEY = "gsk_TESTTESTTESTTESTTEST12345"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in PROVIDER_ENV_VARS.values():
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("AURA_LLM_CONFIG_FILE", raising=False)


def make_settings(**kw: object) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg, arg-type]


def test_default_catalog_is_valid_and_routes_reference_known_models() -> None:
    cat = load_catalog()
    assert set(cat.providers) == set(PROVIDER_ENV_VARS)
    assert set(cat.routing) == set(Purpose)
    for purpose, cands in cat.routing.items():
        assert cands, purpose
        for c in cands:
            assert c.model in cat.providers[c.provider].models, (purpose, c)
    assert cat.providers["mistral"].paid_only
    assert not cat.providers["cohere"].auto_fallback
    emb = cat.providers["gemini"].models["gemini-embedding-2"]
    assert emb.capabilities == [Capability.EMBEDDINGS] and emb.embedding_dim == 3072


def test_deep_merge_semantics() -> None:
    base = {"a": {"b": 1, "c": [1, 2]}, "d": 1}
    assert deep_merge(base, {"a": {"c": [3]}, "e": 2}) == {"a": {"b": 1, "c": [3]}, "d": 1, "e": 2}
    assert base == {"a": {"b": 1, "c": [1, 2]}, "d": 1}


def test_catalog_override_file_merges(tmp_path: Path) -> None:
    override = tmp_path / "llm.yaml"
    override.write_text(
        """
providers:
  groq:
    models:
      openai/gpt-oss-20b:
        tier: strong
        input_price_per_mtok: 0.1
      llama-3.1-8b-instant:
        disabled: true
      my-new-model:
        capabilities: [chat, tools]
        tier: fast
routing:
  action:
    - {provider: groq, model: my-new-model}
""",
        encoding="utf-8",
    )
    cat = load_catalog(override)
    groq = cat.providers["groq"]
    m = groq.models["openai/gpt-oss-20b"]
    assert m.tier == "strong" and m.input_price_per_mtok == 0.1
    assert m.capabilities == [Capability.CHAT, Capability.TOOLS, Capability.STRUCTURED, Capability.STREAM]  # kept
    assert m.quirks["no_tools_with_response_format"] is True  # kept
    assert [x.id for x in cat.model_infos("groq")].count("llama-3.1-8b-instant") == 0
    assert "my-new-model" in groq.models
    assert [(c.provider, c.model) for c in cat.routing[Purpose.ACTION]] == [("groq", "my-new-model")]
    assert len(cat.routing[Purpose.PLANNING]) == len(load_catalog().routing[Purpose.PLANNING])  # untouched


@pytest.mark.parametrize("content", ["providers: [1, 2", "- just a list", "routing: {nonsense: []}"])
def test_invalid_override_raises_configuration_error(tmp_path: Path, content: str) -> None:
    f = tmp_path / "bad.yaml"
    f.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_catalog(f)
    with pytest.raises(ConfigurationError):
        load_catalog(tmp_path / "missing.yaml")


async def test_build_registry_only_configured_providers() -> None:
    s = make_settings(GEMINI_API_KEY=GEMINI_KEY, GROQ_API_KEY=GROQ_KEY, OLLAMA_BASE_URL="http://127.0.0.1:11434")
    reg = build_provider_registry(s)
    assert reg.configured() == ["gemini", "groq", "ollama"]
    assert reg.get("gemini").name == "gemini"
    with pytest.raises(ProviderNotConfigured) as ei:
        reg.get("mistral")
    assert "MISTRAL_API_KEY" in str(ei.value)
    known = {k.name: k for k in reg.all_known()}
    assert known["openrouter"].configured is False and known["openrouter"].models
    assert known["gemini"].configured is True
    status = {s["name"]: s for s in reg.status()}
    assert set(status) == set(PROVIDER_ENV_VARS)
    assert status["gemini"]["healthy"] is None and status["gemini"]["configured"] is True
    assert status["cerebras"]["detail"] == "not configured: set CEREBRAS_API_KEY"
    assert "paid only" in status["mistral"]["detail"]
    m0 = status["gemini"]["models"][0]
    assert set(m0) == {"id", "capabilities", "context_window", "tier"}
    dumped = json.dumps(reg.status())
    assert GEMINI_KEY not in dumped and GROQ_KEY not in dumped
    await reg.aclose()


async def test_empty_key_is_not_configured() -> None:
    reg = build_provider_registry(make_settings(GROQ_API_KEY="  "))
    assert reg.configured() == []
    router = LLMRouter(reg, reg.catalog)
    assert not router.available(Purpose.PLANNING)
    assert all(r["candidates"] == [] for r in router.routes())


async def test_router_routes_with_default_catalog() -> None:
    reg = build_provider_registry(make_settings(GEMINI_API_KEY=GEMINI_KEY, GROQ_API_KEY=GROQ_KEY))
    router = LLMRouter(reg, reg.catalog)
    plan = router.candidates(Purpose.PLANNING)
    # catalog order (2026-12-14 latency measurements): openrouter (unconfigured here) -> groq -> gemini
    assert (plan[0].provider, plan[0].model.id) == ("groq", "openai/gpt-oss-120b")
    assert (plan[1].provider, plan[1].model.id) == ("gemini", "gemini-3.8-flash")
    action = router.candidates(Purpose.ACTION, [Capability.TOOLS])
    assert (action[0].provider, action[0].model.id) == ("groq", "openai/gpt-oss-20b")
    emb = router.candidates(Purpose.EMBEDDINGS)
    assert emb[0].model.id == "gemini-embedding-2"
    assert all(Capability.EMBEDDINGS in c.model.capabilities for c in emb)
    await reg.aclose()


@respx.mock
async def test_registry_health_live_check() -> None:
    reg = build_provider_registry(make_settings(GROQ_API_KEY=GROQ_KEY))
    respx.get("https://api.groq.com/openai/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "x"}]})
    )
    st = await reg.health("groq")
    assert st["healthy"] is True and "1 models" in st["detail"]
    st2 = await reg.health("gemini")  # known but unconfigured
    assert st2["configured"] is False and st2["healthy"] is None
    with pytest.raises(NotFoundError):
        await reg.health("nope")
    await reg.aclose()


@respx.mock
async def test_registry_health_failure_redacted() -> None:
    reg = build_provider_registry(make_settings(GROQ_API_KEY=GROQ_KEY))
    respx.get("https://api.groq.com/openai/v1/models").mock(
        return_value=httpx.Response(401, json={"error": {"message": f"Invalid API Key: {GROQ_KEY}"}})
    )
    st = await reg.health("groq")
    assert st["healthy"] is False and GROQ_KEY not in json.dumps(st)
    await reg.aclose()


async def test_override_via_settings_llm_config_file(tmp_path: Path) -> None:
    f = tmp_path / "o.yaml"
    f.write_text("providers:\n  ollama:\n    models:\n      llama9:\n        capabilities: [chat]\n", encoding="utf-8")
    reg = build_provider_registry(make_settings(OLLAMA_BASE_URL="http://localhost:11434", llm_config_file=f))
    assert "llama9" in [m.id for m in reg.get("ollama").models()]
    await reg.aclose()


def test_registry_get_unknown_without_env_hint() -> None:
    reg = ProviderRegistry(load_catalog())
    with pytest.raises(ProviderNotConfigured):
        reg.get("custom")
