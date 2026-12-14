"""Centralized configuration.

All configuration is read from environment variables (optionally a `.env` file).
Secrets are typed as ``SecretStr`` so they never render in reprs, logs or API output.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AURA_",
        env_file=(str(REPO_ROOT / ".env"), str(BACKEND_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- application ---
    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = False
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"])
    # Optional bearer token protecting the API. Strongly recommended outside localhost.
    api_token: SecretStr | None = None

    # --- persistence ---
    database_url: str = f"sqlite+aiosqlite:///{BACKEND_ROOT / 'data' / 'aura.db'}"
    qdrant_url: str | None = None
    qdrant_api_key: SecretStr | None = None
    redis_url: str | None = None
    data_dir: Path = BACKEND_ROOT / "data"

    # --- security / sandbox ---
    # Directories the agent may read/write. Anything outside is denied.
    workspace_dirs: list[Path] = Field(default_factory=lambda: [BACKEND_ROOT / "data" / "workspace"])
    # Permission levels granted without asking. SENSITIVE always requires approval.
    auto_approve_levels: list[str] = Field(default_factory=lambda: ["READ", "WRITE", "EXECUTE"])
    # Set to true ONLY when running inside the AURA sandbox container/VM (deployment/sandbox).
    # When false, commands that can run arbitrary code require human approval.
    sandboxed: bool = False
    command_timeout_s: float = 120.0
    max_output_bytes: int = 200_000
    allow_network_for_commands: bool = False
    browser_headless: bool = True
    # Let AURA send real mouse/keyboard input to THIS machine's desktop (macOS). Off by default:
    # without it (and without ``sandboxed``) desktop input capabilities are not advertised;
    # screenshots/observation still work. Input always goes through policy and approvals.
    desktop_host_control: bool = False
    # Apps ``desktop_open_app`` may open without approval. Terminals, System Settings, password
    # managers and other protected apps always need approval regardless of this list.
    desktop_app_allowlist: list[str] = Field(default_factory=lambda: ["TextEdit", "Calculator", "Notes", "Preview"])
    browser_allowed_domains: list[str] = Field(default_factory=list)  # empty = all non-blocked
    browser_blocked_domains: list[str] = Field(default_factory=list)

    # --- agent runtime ---
    max_steps_per_task: int = 40
    max_replans: int = 3
    max_action_retries: int = 2
    task_timeout_s: float = 1800.0
    approval_timeout_s: float = 900.0

    # --- LLM providers (all optional; free tiers) ---
    gemini_api_key: SecretStr | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    groq_api_key: SecretStr | None = Field(default=None, validation_alias="GROQ_API_KEY")
    openrouter_api_key: SecretStr | None = Field(default=None, validation_alias="OPENROUTER_API_KEY")
    cerebras_api_key: SecretStr | None = Field(default=None, validation_alias="CEREBRAS_API_KEY")
    mistral_api_key: SecretStr | None = Field(default=None, validation_alias="MISTRAL_API_KEY")
    cohere_api_key: SecretStr | None = Field(default=None, validation_alias="COHERE_API_KEY")
    ollama_base_url: str | None = Field(default=None, validation_alias="OLLAMA_BASE_URL")
    # Optional YAML overriding model catalog / routing (see docs/model-providers.md)
    llm_config_file: Path | None = None
    llm_request_timeout_s: float = 60.0
    llm_max_retries: int = 2

    # --- integrations ---
    # MCP servers (configured in <data_dir>/mcp_servers.json) are only started and their tools only
    # registered when this is true. Off by default: MCP servers are external code.
    mcp_enabled: bool = False

    # --- observability ---
    # Export OpenTelemetry traces over OTLP/HTTP. Needs the optional ``otel`` extra
    # (pip install -e ".[otel]"); without it, or when disabled, tracing is a no-op.
    otel_enabled: bool = False
    # OTLP/HTTP traces endpoint, e.g. http://localhost:4318/v1/traces. None = exporter default
    # (honours OTEL_EXPORTER_OTLP_ENDPOINT / OTEL_EXPORTER_OTLP_TRACES_ENDPOINT).
    otel_endpoint: str | None = None
    otel_service_name: str = "aura-backend"

    @field_validator("workspace_dirs", mode="after")
    @classmethod
    def _resolve_dirs(cls, v: list[Path]) -> list[Path]:
        return [p.expanduser().resolve() for p in v]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
