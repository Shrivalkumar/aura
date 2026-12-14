"""Model catalog loading and the provider registry.

``build_provider_registry(settings)`` registers only providers that are configured
(API key present, or ``OLLAMA_BASE_URL`` set for Ollama). Unconfigured providers stay
visible through ``all_known()`` / ``status()`` so the UI can tell users what to set.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, SecretStr, ValidationError

from app.config.settings import Settings
from app.core.errors import ConfigurationError, NotFoundError, ProviderNotConfigured
from app.llm.base import Capability, LLMProvider, ModelInfo, Purpose
from app.llm.providers import PROVIDER_CLASSES, PROVIDER_ENV_VARS
from app.observability.logging import get_logger, redact_text

log = get_logger("aura.llm.registry")

DEFAULT_CATALOG_PATH = Path(__file__).with_name("catalog.yaml")


# ----------------------------------------------------------------------------- catalog
class CatalogModel(BaseModel):
    capabilities: list[Capability]
    tier: Literal["strong", "fast", "small"] = "fast"
    context_window: int | None = None
    embedding_dim: int | None = None
    quirks: dict[str, Any] = Field(default_factory=dict)
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None
    notes: str = ""
    disabled: bool = False


class ProviderCatalog(BaseModel):
    base_url: str | None = None
    native_base_url: str | None = None
    health_path: str | None = "/models"
    extra_headers: dict[str, str] = Field(default_factory=dict)
    notes: str = ""
    paid_only: bool = False
    auto_fallback: bool = True
    models: dict[str, CatalogModel] = Field(default_factory=dict)


class RouteCandidate(BaseModel):
    provider: str
    model: str


class Catalog(BaseModel):
    providers: dict[str, ProviderCatalog] = Field(default_factory=dict)
    routing: dict[Purpose, list[RouteCandidate]] = Field(default_factory=dict)

    def model_infos(self, provider: str) -> list[ModelInfo]:
        pc = self.providers.get(provider)
        if pc is None:
            return []
        return [
            ModelInfo(
                id=model_id,
                provider=provider,
                capabilities=frozenset(m.capabilities),
                context_window=m.context_window,
                tier=m.tier,
                embedding_dim=m.embedding_dim,
                quirks=dict(m.quirks),
                input_price_per_mtok=m.input_price_per_mtok,
                output_price_per_mtok=m.output_price_per_mtok,
            )
            for model_id, m in pc.models.items()
            if not m.disabled
        ]


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base``. Lists and scalars are replaced."""
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigurationError(f"cannot read LLM catalog file {path}: {exc.strerror}") from None
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"invalid YAML in LLM catalog file {path}: {exc}") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigurationError(f"LLM catalog file {path} must contain a mapping at the top level")
    return data


def load_catalog(override_path: Path | None = None, *, base_path: Path = DEFAULT_CATALOG_PATH) -> Catalog:
    """Load the built-in catalog, deep-merged with an optional override file."""
    data = _read_yaml(base_path)
    if override_path is not None:
        data = deep_merge(data, _read_yaml(Path(override_path).expanduser()))
    try:
        return Catalog.model_validate(data)
    except ValidationError as exc:
        raise ConfigurationError(f"invalid LLM catalog: {exc}") from None


# ---------------------------------------------------------------------------- registry
class KnownProvider(BaseModel):
    name: str
    configured: bool
    env_var: str | None
    paid_only: bool = False
    notes: str = ""
    models: list[ModelInfo] = Field(default_factory=list)


class ProviderRegistry:
    """Holds configured provider adapters plus catalog knowledge about unconfigured ones."""

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self._providers: dict[str, LLMProvider] = {}
        self._health: dict[str, tuple[bool | None, str]] = {}

    def register(self, provider: LLMProvider) -> None:
        self._providers[provider.name] = provider
        self._health.setdefault(provider.name, (None, "configured (not checked yet)"))

    def get(self, name: str) -> LLMProvider:
        try:
            return self._providers[name]
        except KeyError:
            env = PROVIDER_ENV_VARS.get(name)
            hint = f" Set {env} to enable it." if env else ""
            raise ProviderNotConfigured(f"LLM provider '{name}' is not configured.{hint}") from None

    def is_configured(self, name: str) -> bool:
        return name in self._providers

    def configured(self) -> list[str]:
        return list(self._providers)

    def all_known(self) -> list[KnownProvider]:
        names = list(self.catalog.providers)
        names += [n for n in self._providers if n not in names]
        out: list[KnownProvider] = []
        for name in names:
            pc = self.catalog.providers.get(name)
            prov = self._providers.get(name)
            models = prov.models() if prov is not None else self.catalog.model_infos(name)
            out.append(
                KnownProvider(
                    name=name,
                    configured=prov is not None,
                    env_var=PROVIDER_ENV_VARS.get(name),
                    paid_only=pc.paid_only if pc else False,
                    notes=" ".join((pc.notes if pc else "").split()),
                    models=models,
                )
            )
        return out

    def set_health(self, name: str, healthy: bool | None, detail: str) -> None:
        if name in self._providers:
            self._health[name] = (healthy, redact_text(detail))

    def _status_for(self, kp: KnownProvider) -> dict[str, Any]:
        if kp.configured:
            healthy, detail = self._health.get(kp.name, (None, "configured (not checked yet)"))
        else:
            healthy = None
            detail = f"not configured: set {kp.env_var}" if kp.env_var else "not configured"
            if kp.paid_only:
                detail += " (paid only: free-mode keys get HTTP 402)"
        return {
            "name": kp.name,
            "configured": kp.configured,
            "healthy": healthy,
            "detail": detail,
            "models": [
                {
                    "id": m.id,
                    "capabilities": sorted(c.value for c in m.capabilities),
                    "context_window": m.context_window,
                    "tier": m.tier,
                }
                for m in kp.models
            ],
        }

    def status(self) -> list[dict[str, Any]]:
        """``ProviderStatus[]`` for the API (docs/api.md). Contains no secrets."""
        return [self._status_for(kp) for kp in self.all_known()]

    async def health(self, name: str) -> dict[str, Any]:
        """Run a live (cheap) health check and return the provider's ``ProviderStatus``."""
        known = {kp.name: kp for kp in self.all_known()}
        if name not in known:
            raise NotFoundError(f"unknown LLM provider '{name}'")
        prov = self._providers.get(name)
        if prov is not None:
            ok, detail = await prov.health_check()
            self.set_health(name, ok, detail)
        return self._status_for(known[name])

    async def aclose(self) -> None:
        for prov in self._providers.values():
            try:
                await prov.aclose()
            except Exception as exc:  # closing must not mask shutdown
                log.warning("llm_provider_close_failed", provider=prov.name, error=type(exc).__name__)


def _provider_credentials(settings: Settings, name: str) -> tuple[bool, SecretStr | None, str | None]:
    """(configured, api_key, base_url override) for a provider name."""
    if name == "ollama":
        url = settings.ollama_base_url
        return (bool(url and url.strip()), None, url)
    key = getattr(settings, f"{name}_api_key", None)
    if isinstance(key, SecretStr) and key.get_secret_value().strip():
        return True, key, None
    return False, None, None


def build_provider_registry(settings: Settings, catalog: Catalog | None = None) -> ProviderRegistry:
    """Create a registry containing every configured provider."""
    catalog = catalog or load_catalog(settings.llm_config_file)
    registry = ProviderRegistry(catalog)
    for name, pc in catalog.providers.items():
        cls = PROVIDER_CLASSES.get(name)
        if cls is None:
            log.warning("llm_catalog_unknown_provider", provider=name)
            continue
        configured, key, url_override = _provider_credentials(settings, name)
        if not configured:
            continue
        kwargs: dict[str, Any] = {
            "base_url": url_override or pc.base_url,
            "timeout": settings.llm_request_timeout_s,
            "health_path": pc.health_path,
            "extra_headers": dict(pc.extra_headers) or None,
        }
        if name in ("cohere", "gemini") and pc.native_base_url:
            kwargs["native_base_url"] = pc.native_base_url
        registry.register(cls(key, catalog.model_infos(name), **kwargs))
        log.info("llm_provider_registered", provider=name, models=len(pc.models))
    return registry
