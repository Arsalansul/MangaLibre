---
name: webmanga-docker-ops
description: Operate or diagnose MangaLibre Docker Compose environments, including local services, production deployment preparation, health checks, backups, and safe rollback analysis.
---

# MangaLibre Docker operations

First establish whether the target is local development or production. Read `docs/deploy.html` before planning or performing a production change; it is the authoritative runbook.

## Production checkout

- The production SSH alias is `mangalibre-prod`.
- The MangaLibre repository checkout on the production host is exactly `/opt/mangalibre/MangaLibre`.
- Run every direct remote Git or Docker Compose command from that checkout. Use an explicit prefix such as `ssh mangalibre-prod 'cd /opt/mangalibre/MangaLibre && ...'`.
- Do not substitute `/opt/mangalibre`, `/home/codexagent`, the remote user's home directory, or a guessed working directory. Historical `/opt/mangalibre` examples in `docs/deploy.html` refer to the parent installation directory and are not the repository working directory.
- The allowlisted `/usr/local/sbin/mangalibre-ops` wrapper already resolves its configured repository directory; invoke the wrapper directly rather than prepending a different `cd`.

## Compose selection

- Local/base stack: `docker compose ...`
- Production: `docker compose -f docker-compose.yml -f docker-compose.prod.yml ...`

Do not accidentally run a base-only command against production. Validate configuration with `docker compose config` using the target's exact file set.

## Minimal production commands

When the user asks for a production update command, inspect the changed files and the merged Compose configuration before choosing services. Do not default to a stack-wide `up -d --build` or `build` with no service names.

- Rebuild only services whose image inputs changed: `backend/**` -> `backend`, `frontend/**` or baked `NEXT_PUBLIC_*` values -> `frontend`, and `nyora-bridge/**` -> `nyora-bridge`.
- Runtime-only environment or Compose changes should recreate only the affected services without `--build` when their image inputs did not change.
- `nginx/includes/**` is bind-mounted: validate nginx configuration and reload `nginx`; do not rebuild its image. Changes under `nginx/templates-prod/**` require recreating `nginx` so the entrypoint renders the templates again, but still do not require an image build.
- Do not rebuild `db`, `redis`, `nginx`, or `certbot` merely because application code changed. Do not recreate healthy dependencies unless the relevant configuration or image changed.
- A full-stack rebuild is allowed only when the user explicitly requests it or the inspected changes prove that a shared build input affects every built service. State that reason before giving the command.
- Include explicit affected service names in the proposed Compose command and briefly state why each one is included. If the available diff is insufficient to determine the services safely, give a read-only inspection command first rather than guessing.

## Safe diagnostic order

Prefer read-only evidence first: `ps`, health response, bounded logs, container health, and relevant service configuration. Do not restart or rebuild services merely to diagnose them unless the user requested remediation.

The public health endpoint is `/api/health`. A production rollout is not verified by the homepage alone; check container health and the signals described in `docs/deploy.html`.

## Next.js production image

The frontend uses `output: "standalone"`. Its runtime image must copy `.next/standalone`, `.next/static`, and `public`, then start the generated `server.js` with Node; do not replace that entrypoint with `next start`. Keep `sharp` in production dependencies so `next/image` can optimize images in the standalone runtime.

After changing the frontend image, inspect the resolved runtime command and verify one real `/_next/image` request at two output widths. The responses should be successful and reflect different resized payloads or dimensions, and bounded frontend logs must not contain the standalone `sharp` error.

## Data safety

- Never run `docker compose down -v`.
- PostgreSQL backups must use `pg_dump`; a host filesystem snapshot alone is not treated as a consistent database backup.
- Treat database dumps, `.env`, uploads, and provider caches as sensitive artifacts.
- Before a material update, confirm that a usable backup exists and that the pre-deploy canary evidence required by the runbook has been recorded.
- Do not run `record_canary_baseline --write` until the new deployment is independently verified.

## Authorization boundary

Inspection and local verification are allowed when relevant. A production deploy, restart, restore, destructive cleanup, DNS/TLS change, or secret rotation requires an explicit user request naming that operational intent. State the exact target and expected impact before the mutation.
