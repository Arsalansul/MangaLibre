---
name: webmanga-development
description: Implement, debug, or verify MangaLibre backend, frontend, source-provider, database-schema, and integration changes using this repository's architecture and test conventions.
---

# MangaLibre development

Inspect the relevant route, service, model, schema, and tests before editing. Keep HTTP concerns in `backend/app/api`, application and provider behavior in `backend/app/services`, persistence in `backend/app/models`, and external contracts in `backend/app/schemas`.

Route specialized work before editing: use `$webmanga-design` for material UI or UX decisions, `$webmanga-architecture` when a durable boundary changes, `$webmanga-source-ops` for provider/parser diagnosis, and `$webmanga-data-repair` for corrective SQL or production-data plans. A task may use this skill for implementation after the specialized constraints are established.

## Source and chapter work

- For diagnosis or repair of a particular source, load `$webmanga-source-ops` rather than treating the upstream as a generic HTTP integration.
- Implement source-specific behavior in its chapter-provider adapter.
- Convert upstream data into the neutral source models before synchronization.
- Do not leak an upstream JSON shape into shared synchronization or API responses.
- Preserve the multi-source identity boundary between source mappings, logical chapters, and source releases.
- Treat remote failures, rate limits, missing pages, and stale cache entries as ordinary integration states; preserve the last valid local snapshot where existing behavior does so.

## Schema changes

Use `backend/init_db.py`, not Alembic. Make every statement safe to run again against a populated database. Pair changes with a test that starts from the relevant older shape or verifies the backfill invariant.

## Verification routing

- Backend behavior: run the narrowest relevant pytest files, then expand when shared synchronization, models, configuration, or startup changed.
- Frontend behavior: run type checking first; add lint/build for shared components, routing, configuration, or production-facing changes.
- Cross-service behavior: validate the Compose configuration and use the health endpoint when the stack is available.
- Finish with `git diff --check` and inspect the complete diff for unintended generated or secret-bearing files.

Do not change production state as part of ordinary development verification.
