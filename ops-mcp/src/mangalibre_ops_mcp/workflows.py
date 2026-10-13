from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Protocol

from .config import Settings
from .runner import CommandResult, RemoteCommandError


SERVICES = frozenset({"backend", "frontend", "nginx", "nyora-bridge", "db", "redis"})
REPORTS = frozenset({
    "canary_status",
    "catalog_counts",
    "retired_chapter_diagnostics",
    "unavailable_releases",
})
_SHA = re.compile(r"^[0-9a-f]{40}$")


class Runner(Protocol):
    async def run(self, *arguments: str, timeout: int | None = None) -> CommandResult: ...


def _result(operation: str, result: CommandResult) -> dict[str, object]:
    payload = {"operation": operation, **result.as_dict()}
    if not result.ok:
        raise RemoteCommandError(operation, result)
    return payload


async def get_status(settings: Settings, runner: Runner) -> dict[str, object]:
    return _result("status", await runner.run("status"))


async def get_logs(settings: Settings, runner: Runner, service: str,
                   tail: int = 200) -> dict[str, object]:
    if service not in SERVICES:
        raise ValueError(f"service must be one of: {', '.join(sorted(SERVICES))}")
    if not 20 <= tail <= 500:
        raise ValueError("tail must be between 20 and 500")
    return _result("logs", await runner.run("logs", service, str(tail)))


async def get_db_report(settings: Settings, runner: Runner,
                        report: str) -> dict[str, object]:
    if report not in REPORTS:
        raise ValueError(f"report must be one of: {', '.join(sorted(REPORTS))}")
    return _result(f"db_report:{report}", await runner.run("db-report", report))


async def deploy_preflight(settings: Settings, runner: Runner,
                           commit_sha: str) -> dict[str, object]:
    _validate_sha(commit_sha)
    return _result("deploy_preflight", await runner.run("preflight", commit_sha))


async def deploy(settings: Settings, runner: Runner, commit_sha: str,
                 confirm_commit_sha: str) -> dict[str, object]:
    _validate_sha(commit_sha)
    if confirm_commit_sha != commit_sha:
        raise ValueError("confirm_commit_sha must exactly match commit_sha")
    if not settings.allow_deploy:
        raise PermissionError(
            "deploy is disabled locally; set MANGALIBRE_OPS_ALLOW_DEPLOY=true"
        )
    result = await runner.run("deploy", commit_sha, timeout=settings.deploy_timeout_seconds)
    payload = _result("deploy", result)
    payload["requested_commit"] = commit_sha
    payload["completed_at"] = datetime.now(timezone.utc).isoformat()
    return payload


def _validate_sha(commit_sha: str) -> None:
    if not _SHA.fullmatch(commit_sha):
        raise ValueError("commit_sha must be a full lowercase 40-character Git SHA")
