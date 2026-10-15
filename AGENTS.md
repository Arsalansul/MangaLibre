# MangaLibre agent instructions

## Project map

- `backend/` is a FastAPI application using async SQLAlchemy, PostgreSQL, Redis, Pydantic, and APScheduler.
- `frontend/` is a Next.js 14 App Router application written in TypeScript.
- `nginx/` contains the development and production reverse-proxy configuration.
- `nyora-bridge/` is a separate provider bridge.
- `docker-compose.yml` is the development/base stack. Production additionally applies `docker-compose.prod.yml`.
- `docs/deploy.html` is the authoritative production runbook. `docs/tech-debt.md` records known operational limitations and intentional non-fixes.

## Working rules

- Preserve unrelated user changes. Inspect `git status --short` and the relevant diff before editing.
- Prefer the existing service and provider abstractions over adding source-specific behavior to API routes.
- Keep provider-specific identifiers and payloads inside their adapters. Public synchronization uses the neutral source models.
- Do not bypass FastAPI services by writing application data directly to PostgreSQL unless the task explicitly calls for a reviewed repair or migration.
- Never print, commit, or place secrets in documentation. Treat `.env`, private keys, access tokens, database dumps, and production logs as sensitive.
- Do not perform production mutations, deploys, pushes, merges, issue creation, or secret rotation unless the user explicitly requests that external action.

## Database schema

- `backend/init_db.py` is the schema authority. Schema changes must be repeatable and safe against an existing production database.
- Alembic is retired in this project. Historical revisions remain for reference, and `backend/alembic/env.py` intentionally refuses to run.
- Never run or recommend `alembic upgrade head` for this repository.
- Add focused tests for schema backfills or compatibility behavior.

## Verification

Choose checks proportional to the changed area:

- Backend focused tests: `docker compose --profile test run --rm --build backend-test python -m pytest -q <paths>` when a focused command is supported, otherwise use the full test command documented below.
- Backend full suite: `docker compose --profile test run --rm --build backend-test`.
- Frontend: from `frontend/`, run `npm run type-check`, `npm run lint`, and `npm run build` as appropriate.
- Compose/configuration changes: run `docker compose config` with the same compose files the change targets.
- Always run `git diff --check` before handing off code changes.
- If a relevant check cannot run, report the exact reason; do not claim it passed.

## Production safety

- Use both Compose files for production commands: `docker compose -f docker-compose.yml -f docker-compose.prod.yml ...`.
- Never run `docker compose down -v`; the volumes contain PostgreSQL data and uploaded chapters.
- Before a material production update, follow `docs/deploy.html`, including backup, canary, health, and post-start checks.
- Do not write a new canary baseline immediately after an unverified deployment; that can normalize data loss.

## Project skills

- Use `$webmanga-development` for implementation, debugging, testing, or architectural work in this repository.
- Use `$webmanga-commit` when preparing a commit or commit message.
- Use `$webmanga-docker-ops` for Docker, deployment, production diagnostics, backups, or rollback preparation.
- Use `$webmanga-github-app` for GitHub App authentication, parser-failure issue reporting, permissions, or future MCP access to GitHub.
- Use `$webmanga-design` for frontend design, redesign, visual polish, responsive layout, or UX changes.
- Use `$webmanga-architecture` for cross-cutting design, service boundaries, data-model evolution, integrations, or substantial refactors.
- Use `$webmanga-source-ops` for parser failures, provider diagnostics, source mappings, chapter/page retrieval, or source-specific fixes.
- Use `$webmanga-data-repair` for scoped SQL repairs, production-data correction plans, backfills outside startup schema evolution, or verification of a repair.
- Use `$webmanga-product-research` when comparing manga products or external services to shape a MangaLibre feature or product decision.
- Use `$webmanga-testing` when the primary task is verification, regression testing, browser/UI testing, smoke testing, or designing a test strategy for MangaLibre.
- Use `$webmanga-roadmap` when reading, adding, updating, prioritizing, scheduling, or summarizing tasks in the MangaLibre Google Sheets roadmap.
