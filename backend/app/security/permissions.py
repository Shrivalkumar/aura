"""Permission model.

READ      read-only operations (list/read files, screenshots, page extraction)
WRITE     create or modify files inside the workspace
EXECUTE   run allowlisted commands
EXTERNAL  interact with external websites/services (network egress)
SENSITIVE irreversible or outward-facing: submit forms, send messages, purchase,
          delete files, publish. ALWAYS requires explicit human approval.
"""

from __future__ import annotations

from enum import StrEnum


class Permission(StrEnum):
    READ = "READ"
    WRITE = "WRITE"
    EXECUTE = "EXECUTE"
    EXTERNAL = "EXTERNAL"
    SENSITIVE = "SENSITIVE"


# SENSITIVE can never be auto-approved, regardless of configuration.
NEVER_AUTO_APPROVE: frozenset[Permission] = frozenset({Permission.SENSITIVE})


def parse_levels(values: list[str]) -> frozenset[Permission]:
    out: set[Permission] = set()
    for v in values:
        p = Permission(v.strip().upper())
        if p in NEVER_AUTO_APPROVE:
            continue
        out.add(p)
    return frozenset(out)
