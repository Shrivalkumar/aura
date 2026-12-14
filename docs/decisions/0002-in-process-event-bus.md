# ADR-0002: In-process event bus; Redis optional
Date: 2026-12-14 · Status: accepted

**Context.** The UI needs live updates. The directive lists Redis but requires the app to work without it.

**Decision.** `core/events.EventBus` uses bounded asyncio queues per subscriber and drops the oldest events for slow consumers, so the runtime never blocks. Redis is not used yet. If AURA runs multiple workers, an `EventBus` implementation backed by Redis pub/sub can replace it behind the same `publish`/`subscribe` interface.

**Consequences.** Zero infrastructure for development. Events published before a client connects are not replayed. The UI reloads state over REST on (re)connect, so no state is lost.
