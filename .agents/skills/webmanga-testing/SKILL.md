---
name: webmanga-testing
description: Verify MangaLibre changes with focused backend, frontend, browser, Compose, MCP, and read-only production smoke tests; use when testing or regression confidence is the primary task rather than implementation.
---

# MangaLibre testing

Start from the behavior or risk being verified. Inspect the changed boundary and its existing tests before choosing commands. Prefer the smallest check that can disprove the expected behavior, then expand when the change affects shared models, synchronization, configuration, routing, or production startup.

## Test routing

- Backend behavior: run focused pytest paths through `backend-test`; use the full backend suite when shared services, models, configuration, startup, or synchronization changed.
- Frontend static confidence: from `frontend/`, run `npm run type-check` first, then `npm run lint` and `npm run build` when shared components, routing, configuration, or production output are affected.
- Frontend production-image changes: inspect the built image's command and required standalone artifacts, start it through the target Compose configuration, and exercise a real `/_next/image` URL at two widths. Confirm that optimization changes the payload or dimensions and that bounded frontend logs contain no missing-`sharp` error.
- Browser behavior: use `$webapp-testing` when available. Test the rendered local application, wait for the dynamic page state, cover the user-visible interaction and failure state, and inspect browser console/network errors. Do not add a permanent browser-test dependency merely for an ad hoc smoke test unless the user asks for a maintained suite.
- Compose changes: validate the exact target configuration. Production configuration always uses both `docker-compose.yml` and `docker-compose.prod.yml`.
- MCP changes: run `ops-mcp` pytest and Python compilation, inspect registered tool schemas/annotations, and test the root wrapper's allowlisted read-only operations before considering deploy behavior.

## Data and external boundaries

Use isolated test data, mocks, or disposable local services for writes. Tests must not create real GitHub issues, alter source mappings, write canary baselines, mutate production data, restart production services, or deploy unless the user explicitly authorizes that exact operation.

When the user asks for a production smoke test, prefer the MangaLibre MCP read-only tools: health, status, bounded redacted logs, and predefined database reports. Treat production logs and database output as sensitive; return only the evidence needed for the conclusion.

## Regression quality

Reproduce the failure before claiming a fix when practical. Assert externally meaningful behavior and invariants rather than implementation wording. For provider work, include the observed upstream shape and one healthy case from the same source. For schema evolution, test against the relevant older shape and verify repeatability. For write races or retries, cover idempotency or concurrency where that is the actual risk.

Finish with `git diff --check`. Report checks as passed, failed, or not run, including the exact command and reason for anything unavailable. Never infer that an unexecuted suite passed.
