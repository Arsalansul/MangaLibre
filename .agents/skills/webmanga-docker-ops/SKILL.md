---
name: webmanga-docker-ops
description: Operate or diagnose MangaLibre Docker Compose environments, including local services, production deployment preparation, health checks, backups, and safe rollback analysis.
---

# MangaLibre Docker operations

First establish whether the target is local development or production. Read `docs/deploy.html` before planning or performing a production change; it is the authoritative runbook.

## Compose selection

- Local/base stack: `docker compose ...`
- Production: `docker compose -f docker-compose.yml -f docker-compose.prod.yml ...`

Do not accidentally run a base-only command against production. Validate configuration with `docker compose config` using the target's exact file set.

## Safe diagnostic order

Prefer read-only evidence first: `ps`, health response, bounded logs, container health, and relevant service configuration. Do not restart or rebuild services merely to diagnose them unless the user requested remediation.

The public health endpoint is `/api/health`. A production rollout is not verified by the homepage alone; check container health and the signals described in `docs/deploy.html`.

## Data safety

- Never run `docker compose down -v`.
- PostgreSQL backups must use `pg_dump`; a host filesystem snapshot alone is not treated as a consistent database backup.
- Treat database dumps, `.env`, uploads, and provider caches as sensitive artifacts.
- Before a material update, confirm that a usable backup exists and that the pre-deploy canary evidence required by the runbook has been recorded.
- Do not run `record_canary_baseline --write` until the new deployment is independently verified.

## Authorization boundary

Inspection and local verification are allowed when relevant. A production deploy, restart, restore, destructive cleanup, DNS/TLS change, or secret rotation requires an explicit user request naming that operational intent. State the exact target and expected impact before the mutation.
