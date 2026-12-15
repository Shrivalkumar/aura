"""Composition root: builds and owns every long-lived component.

Optional modules degrade gracefully: if a subsystem fails to initialize, the
error is logged and surfaced in /api/system/status rather than crashing the app.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from app.agent.planner.planner import Planner
from app.agent.runtime.executor import ActionExecutor
from app.agent.runtime.loop import TaskRunner
from app.agent.runtime.manager import TaskManager
from app.agent.runtime.observer import Observer
from app.agent.runtime.skill_task import SkillTaskRunner
from app.agent.state.repository import TaskRepository
from app.computer.base import ComputerManagerProtocol
from app.config.settings import BACKEND_ROOT, Settings
from app.core.events import EventBus
from app.database.models import LLMCallRow
from app.database.session import Database
from app.llm.base import EmbedInputType
from app.llm.registry import ProviderRegistry, build_provider_registry, load_catalog
from app.llm.router import CallRecord, LLMRouter
from app.memory.store import MemoryStore
from app.observability.logging import get_logger, register_secret
from app.schemas.agent import TaskOptions
from app.security.approvals import ApprovalService
from app.security.audit import AuditLog
from app.security.killswitch import KillSwitch
from app.security.permissions import parse_levels
from app.security.policy import PolicyEngine
from app.security.sandbox import CommandPolicy, PathGuard
from app.services.memory_adapter import MemoryService
from app.services.skills import SkillService
from app.skills.store import SkillStore
from app.tools.registry import ToolRegistry

log = get_logger(__name__)


class RouterEmbedder:
    """Memory Embedder backed by the LLM router (None-safe: raises if no embedding provider).

    ``input_type`` is optional so the call stays compatible with the memory ``Embedder``
    protocol: memory writes should pass ``"document"`` and searches ``"query"``; ``None``
    keeps each provider's default (symmetric) behaviour.
    """

    def __init__(self, router: LLMRouter) -> None:
        self.router = router

    async def embed(
        self, texts: list[str], *, input_type: EmbedInputType | None = None
    ) -> tuple[list[list[float]], str]:
        return await self.router.embed(texts, input_type=input_type)


@dataclass
class Container:
    settings: Settings
    db: Database
    bus: EventBus
    killswitch: KillSwitch
    audit: AuditLog
    approvals: ApprovalService
    policy: PolicyEngine
    path_guard: PathGuard
    command_policy: CommandPolicy
    registry: ToolRegistry
    executor: ActionExecutor
    repo: TaskRepository
    manager: TaskManager
    providers: ProviderRegistry | None
    router: LLMRouter | None
    computer: ComputerManagerProtocol | None
    memory_store: MemoryStore | None
    memory: MemoryService | None
    skills: SkillService | None
    mcp: Any = None
    init_errors: dict[str, str] = field(default_factory=dict)

    async def startup(self) -> None:
        if self.providers is not None and self.providers.configured():
            # Cheap background health probes so the status page isn't "unknown" until a manual check.
            self._health_task = asyncio.create_task(self._probe_providers(), name="provider-health")
        expired = await self.approvals.expire_orphans()
        interrupted = await self.manager.recover_on_startup()
        if expired or interrupted:
            log.warning("startup_recovery", expired_approvals=expired, interrupted_tasks=len(interrupted))
        if self.skills is not None:
            try:
                n = await self.skills.load_builtins()
                log.info("builtin_skills_loaded", count=n)
            except Exception as e:
                self.init_errors["skills"] = f"{type(e).__name__}: {e}"
                log.error("builtin_skills_failed", exc_info=True)
        if self.mcp is not None:
            try:
                for t in await self.mcp.start():
                    if not self.registry.has(t.spec.name):
                        self.registry.register(t)
            except Exception as e:
                self.init_errors["mcp"] = f"{type(e).__name__}: {e}"
                log.error("mcp_start_failed", exc_info=True)

    async def _probe_providers(self) -> None:
        assert self.providers is not None
        for name in self.providers.configured():
            try:
                await asyncio.wait_for(self.providers.health(name), 20)
            except Exception:
                log.warning("provider_health_probe_failed", provider=name, exc_info=True)

    async def shutdown(self) -> None:
        task = getattr(self, "_health_task", None)
        if task is not None and not task.done():
            task.cancel()
        await self.manager.shutdown()
        for name, closer in (
            ("mcp", getattr(self.mcp, "stop", None)),
            ("computer", getattr(self.computer, "shutdown", None)),
            ("providers", getattr(self.providers, "aclose", None)),
        ):
            if closer is None:
                continue
            try:
                await closer()
            except Exception:
                log.warning("shutdown_component_failed", component=name, exc_info=True)
        await self.db.dispose()


def build_container(settings: Settings, *, llm_override: Any = None) -> Container:
    """``llm_override`` replaces the LLM router for planning (tests/benchmarks with scripted models only)."""
    for secret in (
        settings.gemini_api_key,
        settings.groq_api_key,
        settings.openrouter_api_key,
        settings.cerebras_api_key,
        settings.mistral_api_key,
        settings.cohere_api_key,
        settings.api_token,
        settings.qdrant_api_key,
    ):
        if secret is not None:
            register_secret(secret.get_secret_value())

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    errors: dict[str, str] = {}
    db = Database(settings.database_url)
    bus = EventBus()
    killswitch = KillSwitch()
    audit = AuditLog(db)
    approvals = ApprovalService(db, bus, audit, timeout_s=settings.approval_timeout_s)
    policy = PolicyEngine(parse_levels(settings.auto_approve_levels), killswitch)
    # AURA's own project directory and data dir are never writable by the agent (see PathGuard).
    path_guard = PathGuard(settings.workspace_dirs, protected=[BACKEND_ROOT.parent, settings.data_dir])
    command_policy = CommandPolicy(allow_network=settings.allow_network_for_commands)
    repo = TaskRepository(db, bus)

    # --- LLM
    providers: ProviderRegistry | None = None
    router: LLMRouter | None = None
    try:
        catalog = load_catalog(settings.llm_config_file)
        providers = build_provider_registry(settings, catalog)

        async def on_call(rec: CallRecord) -> None:
            try:
                async with db.session() as s:
                    s.add(
                        LLMCallRow(
                            task_id=rec.task_id,
                            provider=rec.provider,
                            model=rec.model,
                            purpose=rec.purpose,
                            operation=rec.operation,
                            input_tokens=rec.input_tokens,
                            output_tokens=rec.output_tokens,
                            duration_ms=rec.duration_ms,
                            retries=rec.retries,
                            success=rec.success,
                            error_code=rec.error_code,
                            estimated_cost_usd=rec.estimated_cost_usd,
                            routing_reason=rec.routing_reason,
                        )
                    )
            except Exception:
                log.warning("llm_call_record_failed", exc_info=True)
            bus.publish(
                "llm.call",
                rec.task_id,
                provider=rec.provider,
                model=rec.model,
                purpose=rec.purpose,
                success=rec.success,
                duration_ms=rec.duration_ms,
                error_code=rec.error_code,
            )

        router = LLMRouter(providers, catalog, max_retries=settings.llm_max_retries, on_call=on_call)
    except Exception as e:
        errors["llm"] = f"{type(e).__name__}: {e}"
        log.error("llm_init_failed", exc_info=True)

    # --- computer
    computer: ComputerManagerProtocol | None = None
    try:
        from app.computer.manager import ComputerManager

        computer = ComputerManager(settings, killswitch=killswitch)
    except Exception as e:
        errors["computer"] = f"{type(e).__name__}: {e}"
        log.error("computer_init_failed", exc_info=True)

    # --- tools
    registry = ToolRegistry()
    builders: list[tuple[str, str, str]] = [
        ("filesystem", "app.tools.filesystem", "build_filesystem_tools"),
        ("terminal", "app.tools.terminal", "build_terminal_tools"),
        ("development", "app.tools.development", "build_development_tools"),
        ("browser", "app.tools.browser", "build_browser_tools"),
        ("desktop", "app.tools.desktop", "build_desktop_tools"),
    ]
    import importlib

    for name, module, fn in builders:
        if name in ("browser", "desktop") and computer is None:
            continue
        try:
            registry.register_many(getattr(importlib.import_module(module), fn)())
        except Exception as e:
            errors[f"tools.{name}"] = f"{type(e).__name__}: {e}"
            log.error("tool_init_failed", group=name, exc_info=True)

    # MCP servers run external code: discovery and tool registration only when explicitly enabled.
    mcp: Any = None
    if settings.mcp_enabled:
        try:
            from app.tools.mcp.manager import McpManager

            mcp = McpManager.from_settings(settings)
        except Exception as e:
            errors["mcp"] = f"{type(e).__name__}: {e}"
    else:
        log.info("mcp_disabled", hint="set AURA_MCP_ENABLED=true to start MCP servers")

    executor = ActionExecutor(
        registry=registry,
        policy=policy,
        approvals=approvals,
        audit=audit,
        killswitch=killswitch,
        path_guard=path_guard,
        db=db,
        settings=settings,
        computer=computer,
    )

    # --- memory & skills
    memory_store: MemoryStore | None = None
    memory: MemoryService | None = None
    skills: SkillService | None = None
    try:
        qdrant = None
        if settings.qdrant_url:
            try:
                from qdrant_client import AsyncQdrantClient

                from app.memory.retrieval.qdrant_index import QdrantIndex

                key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
                qdrant = QdrantIndex(AsyncQdrantClient(url=settings.qdrant_url, api_key=key))
            except Exception as e:
                errors["qdrant"] = f"{type(e).__name__}: {e}"
        has_embeddings = router is not None and router.available(
            __import__("app.llm.base", fromlist=["Purpose"]).Purpose.EMBEDDINGS
        )
        memory_store = MemoryStore(db, RouterEmbedder(router) if (router and has_embeddings) else None, qdrant)
        skills = SkillService(SkillStore(db), executor, repo, path_guard)
        memory = MemoryService(memory_store, bus, skills)
    except Exception as e:
        errors["memory"] = f"{type(e).__name__}: {e}"
        log.error("memory_init_failed", exc_info=True)

    observer = Observer(computer=computer, path_guard=path_guard, bus=bus, save_png=executor.save_png)

    from app.core.errors import ProviderNotConfigured

    class _NoLLM:
        async def generate_structured(self, *a: Any, **k: Any) -> Any:
            raise ProviderNotConfigured(
                "No LLM provider is configured. Set at least one of GEMINI_API_KEY, GROQ_API_KEY, "
                "OPENROUTER_API_KEY, CEREBRAS_API_KEY or OLLAMA_BASE_URL (see .env.example)."
            )

    llm: Any = llm_override or (router if router is not None else _NoLLM())

    def planner_factory(role: str) -> Planner:
        return Planner(llm, role)

    mem_port: Any = memory
    if mem_port is None:
        from app.services.null_memory import NullMemory

        mem_port = NullMemory()

    def runner_factory(*, task_id: str, gate: Any, role: str, child_runner: Any) -> Any:
        return TaskRunner(
            task_id=task_id,
            repo=repo,
            planner=planner_factory(role),
            executor=executor,
            registry=registry,
            memory=mem_port,
            observer=observer,
            settings=settings,
            gate=gate,
            child_runner=child_runner,
        )

    manager = TaskManager(
        repo=repo,
        runner_factory=runner_factory,
        planner_factory=planner_factory,
        killswitch=killswitch,
        settings=settings,
        registry=registry,
        computer=computer,
    )

    # Skill tasks: choose the deterministic runner when options.skill is set.
    base_factory = runner_factory

    def routed_factory(*, task_id: str, gate: Any, role: str, child_runner: Any) -> Any:
        return _RoutingRunner(
            task_id,
            repo,
            skills,
            gate,
            lambda: base_factory(task_id=task_id, gate=gate, role=role, child_runner=child_runner),
        )

    manager.runner_factory = routed_factory

    return Container(
        settings=settings,
        db=db,
        bus=bus,
        killswitch=killswitch,
        audit=audit,
        approvals=approvals,
        policy=policy,
        path_guard=path_guard,
        command_policy=command_policy,
        registry=registry,
        executor=executor,
        repo=repo,
        manager=manager,
        providers=providers,
        router=router,
        computer=computer,
        memory_store=memory_store,
        memory=memory,
        skills=skills,
        mcp=mcp,
        init_errors=errors,
    )


class _RoutingRunner:
    """Picks SkillTaskRunner or TaskRunner at run time based on the task's options."""

    def __init__(
        self, task_id: str, repo: TaskRepository, skills: SkillService | None, gate: Any, make_llm_runner: Any
    ) -> None:
        self.task_id = task_id
        self.repo = repo
        self.skills = skills
        self.gate = gate
        self.make_llm_runner = make_llm_runner
        self.user_messages: list[str] = []
        self._inner: Any = None

    async def run(self) -> Any:
        task = await self.repo.get(self.task_id)
        opts = TaskOptions(**(task.options or {}))
        if opts.skill and self.skills is not None and task.plan is None:
            self._inner = SkillTaskRunner(task_id=self.task_id, repo=self.repo, skills=self.skills, gate=self.gate)
        else:
            self._inner = self.make_llm_runner()
        self._inner.user_messages = self.user_messages  # share the queue
        return await self._inner.run()
