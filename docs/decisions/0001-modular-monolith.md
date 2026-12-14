# ADR-0001: Modular monolith
Date: 2026-12-14 · Status: accepted

**Context.** AURA has many subsystems: LLM, perception, runtime, memory, security, UI. Microservices would add network failure modes, deployment complexity and distributed state before any scaling need exists.

**Decision.** AURA is a single FastAPI process with strict module boundaries and a one-directional dependency graph (`docs/architecture.md`). Interfaces (`LLMProvider`, `ComputerSession`, `Tool`, memory ports) are defined first, so a module can be extracted behind the same interface later.

**Consequences.** Simple local development and debugging. Concurrency is bounded per process (max 4 concurrent root tasks by default). Horizontal scale-out would need a shared event bus and task queue (ADR-0002).
