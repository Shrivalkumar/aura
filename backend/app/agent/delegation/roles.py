"""Specialist runtime agents: role -> tool categories and environment."""

from __future__ import annotations

from dataclasses import dataclass

from app.tools.registry import ToolRegistry


@dataclass(frozen=True)
class RoleSpec:
    role: str
    categories: frozenset[str]
    environment: str  # browser | none
    read_only: bool = False


ROLES: dict[str, RoleSpec] = {
    "research": RoleSpec("research", frozenset({"browser", "filesystem"}), "browser"),
    "browser": RoleSpec("browser", frozenset({"browser"}), "browser"),
    "coding": RoleSpec("coding", frozenset({"filesystem", "terminal", "development"}), "none"),
    "data_analysis": RoleSpec("data_analysis", frozenset({"filesystem", "terminal"}), "none"),
    "verification": RoleSpec(
        "verification", frozenset({"filesystem", "terminal", "development", "browser"}), "none", read_only=True
    ),
    "reporting": RoleSpec("reporting", frozenset({"filesystem"}), "none"),
}


def tools_for_role(registry: ToolRegistry, role: str) -> list[str]:
    spec = ROLES.get(role)
    if spec is None:
        return registry.names()
    tools = registry.subset(categories=spec.categories)
    if spec.read_only:
        from app.security.permissions import Permission

        tools = [t for t in tools if t.spec.permissions <= {Permission.READ}]
    return [t.spec.name for t in tools]
