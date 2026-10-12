from __future__ import annotations

from datetime import datetime, timezone
import re
import shlex
from typing import Protocol

from .config import Settings
from .runner import CommandResult, RemoteCommandError


COMPOSE = "docker compose -f docker-compose.yml -f docker-compose.prod.yml"
SERVICES = frozenset({"backend", "frontend", "nginx", "nyora-bridge", "db", "redis"})
REPORTS = {
    "canary_status": (
        "select signal, streak, updated_at, observed->>'measured_at' as measured_at "
        "from canary_snapshots order by signal"
    ),
    "catalog_counts": (
        "select 'titles' as metric, count(*)::text as value from titles "
        "union all select 'chapters', count(*)::text from chapters"
    ),
    "unavailable_releases": (
        "select source_key, count(*)::text as unavailable "
        "from source_releases where not is_available "
        "group by source_key order by count(*) desc"
    ),
}
_SHA = re.compile(r"^[0-9a-f]{40}$")


class Runner(Protocol):
    async def run(self, script: str, *, timeout: int | None = None) -> CommandResult: ...


def _prefix(settings: Settings) -> str:
    return f"cd {shlex.quote(settings.remote_dir)}\n"


def _result(operation: str, result: CommandResult) -> dict[str, object]:
    payload = {"operation": operation, **result.as_dict()}
    if not result.ok:
        raise RemoteCommandError(operation, result)
    return payload


async def get_status(settings: Settings, runner: Runner) -> dict[str, object]:
    script = _prefix(settings) + f"""set -eu
printf '%s\\n' '--- git ---'
git status --short --branch
git rev-parse HEAD
printf '%s\\n' '--- compose ---'
{COMPOSE} ps --format json
printf '%s\\n' '--- disk ---'
df -h --output=source,size,used,avail,pcent,target / | tail -n 1
"""
    return _result("status", await runner.run(script))


async def get_logs(settings: Settings, runner: Runner, service: str,
                   tail: int = 200) -> dict[str, object]:
    if service not in SERVICES:
        raise ValueError(f"service must be one of: {', '.join(sorted(SERVICES))}")
    if not 20 <= tail <= 500:
        raise ValueError("tail must be between 20 and 500")
    script = _prefix(settings) + f"set -eu\n{COMPOSE} logs --no-color --tail {tail} {service}\n"
    return _result("logs", await runner.run(script))


async def get_db_report(settings: Settings, runner: Runner,
                        report: str) -> dict[str, object]:
    query = REPORTS.get(report)
    if query is None:
        raise ValueError(f"report must be one of: {', '.join(sorted(REPORTS))}")
    script = _prefix(settings) + (
        f"set -eu\n{COMPOSE} exec -T db "
        f"psql -U webmanga -d webmanga --csv -c {shlex.quote(query)}\n"
    )
    return _result(f"db_report:{report}", await runner.run(script))


async def deploy_preflight(settings: Settings, runner: Runner,
                           commit_sha: str) -> dict[str, object]:
    _validate_sha(commit_sha)
    branch = shlex.quote(settings.deploy_branch)
    script = _prefix(settings) + f"""set -eu
test -z "$(git status --porcelain)" || {{ echo 'working tree is dirty' >&2; exit 20; }}
current=$(git rev-parse HEAD)
target=$(git ls-remote --exit-code origin refs/heads/{branch} | cut -f1)
test "$target" = {commit_sha} || {{ echo "requested SHA is not origin/{settings.deploy_branch}: $target" >&2; exit 21; }}
git merge-base --is-ancestor "$current" "$target" || {{ echo 'deployment is not fast-forward' >&2; exit 22; }}
{COMPOSE} exec -T db psql -U webmanga -d webmanga -Atqc "select observed->>'measured_at' from canary_snapshots where signal='releases.orphaned' and (observed->>'measured_at')::timestamptz > now() - interval '30 minutes'"
{COMPOSE} ps
df -h --output=avail,pcent,target / | tail -n 1
"""
    return _result("deploy_preflight", await runner.run(script))


async def deploy(settings: Settings, runner: Runner, commit_sha: str,
                 confirm_commit_sha: str) -> dict[str, object]:
    _validate_sha(commit_sha)
    if confirm_commit_sha != commit_sha:
        raise ValueError("confirm_commit_sha must exactly match commit_sha")
    if not settings.allow_deploy:
        raise PermissionError(
            "deploy is disabled; set MANGALIBRE_OPS_ALLOW_DEPLOY=true in the MCP configuration"
        )

    branch = shlex.quote(settings.deploy_branch)
    backup_dir = shlex.quote(settings.backup_dir)
    health_url = shlex.quote(settings.health_url)
    script = _prefix(settings) + f"""set -euo pipefail
exec 9>/tmp/mangalibre-ops-mcp-deploy.lock
flock -n 9 || {{ echo 'another deployment is running' >&2; exit 30; }}
test -z "$(git status --porcelain)" || {{ echo 'working tree is dirty' >&2; exit 20; }}
git fetch --prune origin {branch}
target=$(git rev-parse origin/{branch})
test "$target" = {commit_sha} || {{ echo "requested SHA is not origin/{settings.deploy_branch}: $target" >&2; exit 21; }}
current=$(git rev-parse HEAD)
git merge-base --is-ancestor "$current" "$target" || {{ echo 'deployment is not fast-forward' >&2; exit 22; }}
measured=$({COMPOSE} exec -T db psql -U webmanga -d webmanga -Atqc "select observed->>'measured_at' from canary_snapshots where signal='releases.orphaned' and (observed->>'measured_at')::timestamptz > now() - interval '30 minutes'")
test -n "$measured" || {{ echo 'orphaned-release canary has no fresh measured_at' >&2; exit 23; }}
mkdir -p {backup_dir}
stamp=$(date -u +%Y%m%dT%H%M%SZ)
dump=/tmp/webmanga-mcp-$stamp.dump
{COMPOSE} exec -T db pg_dump -U webmanga -d webmanga --format=custom --no-owner --no-acl -f "$dump"
{COMPOSE} cp "db:$dump" "{settings.backup_dir}/webmanga-$stamp.dump"
{COMPOSE} exec -T db rm -f "$dump"
git merge --ff-only "$target"
{COMPOSE} up -d --build
{COMPOSE} ps
healthy=0
for attempt in $(seq 1 12); do
  if curl --fail --silent --show-error --max-time 20 {health_url}; then healthy=1; break; fi
  sleep 10
done
test "$healthy" = 1 || {{ echo 'public health endpoint did not recover' >&2; exit 24; }}
printf '\\nDEPLOYED_SHA=%s\\nBACKUP=%s\\n' "$(git rev-parse HEAD)" "{settings.backup_dir}/webmanga-$stamp.dump"
"""
    result = await runner.run(script, timeout=settings.deploy_timeout_seconds)
    payload = _result("deploy", result)
    payload["requested_commit"] = commit_sha
    payload["completed_at"] = datetime.now(timezone.utc).isoformat()
    return payload


def _validate_sha(commit_sha: str) -> None:
    if not _SHA.fullmatch(commit_sha):
        raise ValueError("commit_sha must be a full lowercase 40-character Git SHA")
