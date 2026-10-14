---
name: webmanga-github-app
description: Configure, debug, or extend MangaLibre's GitHub App authentication and parser-failure issue integration, and design future local MCP access without exposing credentials.
---

# MangaLibre GitHub App

The existing integration is implemented in `backend/app/services/github_issues.py` and configured in `backend/app/core/config.py`. It creates deduplicated parser-failure issues and obtains short-lived installation tokens from a GitHub App JWT.

Required configuration names are:

- `GITHUB_ISSUES_REPOSITORY`
- `GITHUB_APP_ID`
- `GITHUB_APP_INSTALLATION_ID`
- `GITHUB_APP_PRIVATE_KEY_BASE64`
- optionally `GITHUB_API_BASE_URL` and `GITHUB_API_TIMEOUT_SECONDS`

Read `.env.example` for the maintained public shape, but never read or expose secret values from `.env` unless the task strictly requires checking presence and the user authorized that inspection.

## Credential handling

- Never commit a GitHub App private key, installation token, personal access token, or populated `.env` value.
- Prefer a dedicated secret manager for production, such as the hosting platform's secret store or a Vault-class service. Inject secrets into the process environment or a tightly permissioned runtime file.
- For a future MCP running on the developer machine, prefer the operating system credential store (Windows Credential Manager), a password-manager CLI such as 1Password CLI, or another local secret manager. The MCP should receive the secret at process start; its config and repository should contain only the secret's name/reference.
- Keep the long-lived private key in the secret store. Installation tokens are short-lived runtime values and should not be persisted.
- Grant the GitHub App only the repository permissions required by its tools. Separate read-only inspection tools from tools that create issues, comments, branches, or commits.

## Changes and verification

Preserve failure isolation: inability to notify GitHub must not replace or mask the parser failure that triggered the report. Preserve issue fingerprint deduplication and early refresh of installation tokens.

Use `backend/tests/test_github_issues.py` for focused verification. Mock GitHub HTTP traffic in tests; never use production credentials or create real issues during an ordinary test run.

External GitHub mutations require an explicit user request even when credentials are available.

## Local parser-issue triage

The local `mangalibre_ops` MCP owns interactive issue triage. Use
`mangalibre_parser_issues` and `mangalibre_parser_issue` for read-only review.
Use `mangalibre_parser_issue_comment` and `mangalibre_parser_issue_close` only
for issues carrying `parser-error`, only after explicit authorization, and only
with `confirm=true`. Close an issue only after the fix has passed relevant
tests and has a local commit; leave a comment containing the commit SHA and
validation result before closing it. This local workflow does not deploy the
fix and must not use production SSH for GitHub API access.

When the user has explicitly authorized an automation to maintain parser-error
issues, that authorization persists for its matching runs: do not stop to ask
again before each comment or close. A parser-error repair is incomplete until
every issue covered by the verified commit has received a concise comment with
the commit SHA and tests and has then been closed. If commenting or closing
fails, report that failure and leave the run incomplete instead of presenting
the code commit as a completed issue pass. Issues intentionally left unresolved
must remain open and receive no misleading completion comment.

## Production handoff

After completing one or more parser-error repairs, always give the user a
copy-pasteable production rollout block for the verified commit. Derive it from
the actual diff and `docs/deploy.html`; do not claim that every repair needs a
database migration or a full-stack rebuild.

- Use both production Compose files in every Compose command:
  `docker-compose.yml` and `docker-compose.prod.yml`.
- Begin in `/opt/mangalibre/MangaLibre`, require `git pull --ff-only`, and name
  the expected commit SHA so the user can verify what was fetched.
- Rebuild and restart only the affected services. Parser/backend changes
  normally require `backend`; include `frontend`, `nyora-bridge`, or `nginx`
  only when their files or build inputs changed.
- If `backend/init_db.py` or another schema authority changed, explicitly say
  that the normal backend startup applies the repeatable schema update. Include
  the runbook's pre-deploy PostgreSQL backup step for a material schema or data
  change. Never recommend Alembic for this repository.
- Include `docker compose ... config`, `up -d --build <services>`, `ps`, the
  public `/api/health` check, and bounded logs for the restarted services.
- Mention any separate, reviewed data-repair command only when the commit
  actually requires it. Do not invent a database update step for parser-only
  code.
- Do not execute the production commands. The user performs the deployment.

Keep the rollout commands together at the end of the report, after the commit
SHA, tests, and closed issue numbers.
