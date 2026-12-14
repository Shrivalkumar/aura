# ADR-0006: Memory in SQL with embedded vectors; Qdrant optional
Date: 2026-12-14 · Status: accepted

**Context.** Single-user agent memory is small (thousands of items). Running Qdrant should not be required for development.

**Decision.** Memories live in the `memories` table with provenance (`source`, `source_task_id`), confidence, `superseded_by` for conflicts, and an optional float32 embedding. Retrieval is hybrid: BM25 lexical plus numpy cosine, fused with reciprocal rank fusion. Without an embedding provider it degrades to lexical, and status reports this honestly. A Qdrant adapter is used when configured.

**Consequences.** Works with zero extra infrastructure. Brute-force cosine is O(n) per query, which is acceptable below about 50k memories. Beyond that, use Qdrant.
