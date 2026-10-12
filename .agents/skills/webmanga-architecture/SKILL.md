---
name: webmanga-architecture
description: Analyze or evolve MangaLibre architecture for cross-cutting features, service boundaries, source integrations, data models, reliability, and substantial refactors without bypassing established invariants.
---

# MangaLibre architecture

Use this skill when a change crosses subsystems or changes a durable boundary. Ordinary localized implementation belongs to `$webmanga-development`.

Start from the current system rather than an idealized rewrite. Read the relevant sections of `README.md`, `PRODUCT.md`, `docs/tech-debt.md`, Compose configuration, and the actual callers and tests. For team publishing work, also read `docs/design-teams.md`.

## Architectural invariants

- PostgreSQL is the source of truth for catalog and user data; Redis is disposable cache and coordination, not authoritative storage.
- External-source behavior belongs behind provider adapters and is normalized before entering shared synchronization.
- Keep source mappings, logical chapters, and source releases distinct. Do not solve identity problems by mixing provider IDs or payloads into shared entities.
- Keep API routes thin enough that background jobs, administrative workflows, and tests can reuse service behavior.
- Preserve graceful degradation around external providers and Redis where the existing product promises it.
- `backend/init_db.py` is the schema authority; Alembic is retired. Schema evolution must be idempotent against populated production databases.
- The production topology is defined by the base and production Compose files together, with nginx as the only public entry point.
- Uploaded media stays behind the storage abstraction. Local volumes and S3-compatible object storage are deployment choices, not separate application models.
- A storage switch must account for existing objects, stable object keys, public versus signed access, cache behavior, rollback, and mixed old/new reads during migration. Changing configuration alone does not migrate data.
- Do not persist a deployment origin in domain data when the existing read path deliberately derives the public URL from configuration.

## Decision process

Define the user or operational outcome, the affected boundaries, and the invariants that must remain true. Compare the smallest viable change with alternatives using concrete trade-offs: data compatibility, rollback, failure isolation, concurrency, security, observability, operational cost, and testability.

Prefer incremental transitions when persistent data or external integrations are involved. Use compatibility reads/writes, backfills, feature switches, or staged cutovers only when their temporary complexity buys a clear rollback or migration advantage. Specify how temporary paths are retired.

For material decisions, leave a concise durable record in the most relevant maintained document or code comment. Record the chosen boundary, rejected alternatives that may otherwise recur, migration/rollback implications, and evidence needed to validate the decision. Do not create architecture documents that merely restate the code.

When a decision depends on competitor behavior, vendor capabilities, pricing, or current external APIs, establish that evidence with `$webmanga-product-research` or authoritative documentation and separate verified facts from architectural inference.

## Validation

Test boundary behavior and failure modes, not only the happy path. Include concurrency or idempotency tests when writes may race, compatibility tests for schema evolution, and degraded-provider/cache tests where applicable. For production-sensitive assumptions that cannot be verified locally, name the required production observation and do not substitute guessed constants.

Architecture analysis does not authorize production mutations, database repairs, deploys, or external actions.
