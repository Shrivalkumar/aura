# ADR-0005: Single security choke point and SENSITIVE-always-approve
Date: 2026-12-14 · Status: accepted

**Decision.** Every action passes `ActionExecutor.execute`, which runs these steps in order: schema validation, kill switch, `PolicyEngine`, `ApprovalService`, timeout, verify, audit. Tools can only *escalate* permissions per call (`permissions_for`, unioned with the static spec). SENSITIVE is stripped from any auto-approve configuration. Arbitrary-code command binaries escalate to SENSITIVE unless `AURA_SANDBOXED=true`.

**Consequences.** One place to review and test (`tests/security`). Bare-host safety is application-level only, as documented in `docs/security.md`.
