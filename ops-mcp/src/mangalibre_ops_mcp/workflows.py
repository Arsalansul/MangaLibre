from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Protocol

from .config import Settings
from .github import GitHubParserIssues
from .runner import CommandResult, RemoteCommandError


SERVICES = frozenset({"backend", "frontend", "nginx", "nyora-bridge", "db", "redis"})
REPORTS = frozenset({
    "ambiguous_queue",
    "canary_status",
    "catalog_counts",
    "retired_chapter_diagnostics",
    "unavailable_releases",
})
_SHA = re.compile(r"^[0-9a-f]{40}$")
_SOURCE = re.compile(r"^[a-z0-9_-]{0,64}$")
_MODERATION_QUERY = re.compile(r"^[^\r\n\x00]{0,120}$")


def _issue_number(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError("issue_number must be a positive integer")
    return value


def _require_github_mutation(settings: Settings, confirm: bool) -> None:
    if not confirm:
        raise ValueError("confirm must be true")
    if not settings.allow_github_mutations:
        raise PermissionError(
            "GitHub mutations are disabled locally; set "
            "MANGALIBRE_OPS_ALLOW_GITHUB_MUTATIONS=true"
        )


async def list_parser_issues(settings: Settings, *, state: str = "open",
                             limit: int = 50) -> dict[str, object]:
    if state not in {"open", "closed", "all"}:
        raise ValueError("state must be open, closed or all")
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    async with GitHubParserIssues(settings) as github:
        issues = await github.list(state=state, limit=limit)
    return {"ok": True, "operation": "github_parser_issues", "issues": issues}


async def get_parser_issue(settings: Settings, *, issue_number: int,
                           comments_limit: int = 100) -> dict[str, object]:
    number = _issue_number(issue_number)
    if not 1 <= comments_limit <= 100:
        raise ValueError("comments_limit must be between 1 and 100")
    async with GitHubParserIssues(settings) as github:
        issue = await github.get(number, comments_limit=comments_limit)
    return {"ok": True, "operation": "github_parser_issue", "issue": issue}


async def comment_parser_issue(settings: Settings, *, issue_number: int,
                               body: str, confirm: bool) -> dict[str, object]:
    _require_github_mutation(settings, confirm)
    number = _issue_number(issue_number)
    body = body.strip()
    if not 1 <= len(body) <= 4_000:
        raise ValueError("comment body must contain between 1 and 4000 characters")
    async with GitHubParserIssues(settings) as github:
        comment = await github.comment(number, body)
    return {"ok": True, "operation": "github_parser_issue_comment", **comment}


async def close_parser_issue(settings: Settings, *, issue_number: int,
                             confirm: bool) -> dict[str, object]:
    _require_github_mutation(settings, confirm)
    number = _issue_number(issue_number)
    async with GitHubParserIssues(settings) as github:
        result = await github.close(number)
    return {"ok": True, "operation": "github_parser_issue_close", **result}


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


async def get_moderation_queue(settings: Settings, runner: Runner, *, page: int,
                               limit: int, status: str,
                               query: str = "") -> dict[str, object]:
    if page < 1:
        raise ValueError("page must be positive")
    if not 1 <= limit <= 30:
        raise ValueError("limit must be between 1 and 30")
    if status not in {"all", "quarantined", "blocked", "public"}:
        raise ValueError("status must be all, quarantined, blocked or public")
    if not _MODERATION_QUERY.fullmatch(query):
        raise ValueError("query must be one line containing at most 120 characters")
    return _result(
        "moderation_queue",
        await runner.run(
            "moderation-list", status, str(page), str(limit), query, timeout=120,
        ),
    )


async def decide_moderation(settings: Settings, runner: Runner, *, title_id: int,
                            action: str, expected_status: str,
                            confirm_title_id: int, confirm: bool,
                            content_rating: str | None = None) -> dict[str, object]:
    if not confirm:
        raise ValueError("confirm must be true")
    if not settings.allow_moderation_mutations:
        raise PermissionError(
            "moderation mutations are disabled locally; set "
            "MANGALIBRE_OPS_ALLOW_MODERATION_MUTATIONS=true"
        )
    if (not isinstance(title_id, int) or isinstance(title_id, bool) or title_id < 1
            or confirm_title_id != title_id):
        raise ValueError("confirm_title_id must exactly match the positive title_id")
    if action not in {"approve", "block", "recheck", "set_rating"}:
        raise ValueError("action must be approve, block, recheck or set_rating")
    if expected_status not in {"public", "quarantined", "blocked"}:
        raise ValueError("expected_status must be public, quarantined or blocked")
    if action == "set_rating" and content_rating not in {
        "safe", "mature", "suggestive", "explicit",
    }:
        raise ValueError("set_rating requires a valid content_rating")
    if action != "set_rating" and content_rating is not None:
        raise ValueError("content_rating is accepted only for set_rating")
    return _result(
        "moderation_decision",
        await runner.run(
            "moderation-decide", str(title_id), action, expected_status,
            content_rating or "-", timeout=120,
        ),
    )


async def get_ambiguous_queue(settings: Settings, runner: Runner, *, page: int,
                              limit: int, source: str = "") -> dict[str, object]:
    if page < 1:
        raise ValueError("page must be positive")
    if not 1 <= limit <= 25:
        raise ValueError("limit must be between 1 and 25")
    if not _SOURCE.fullmatch(source):
        raise ValueError("source must contain only lowercase letters, digits, _ or -")
    return _result(
        "ambiguous_queue",
        await runner.run("ambiguous-list", source or "-", str(page), str(limit), timeout=120),
    )


async def preview_ambiguous_requeue(settings: Settings, runner: Runner) -> dict[str, object]:
    return _result(
        "ambiguous_requeue_preview",
        await runner.run("ambiguous-requeue-preview", timeout=300),
    )


def _candidate_csv(candidate_ids: list[int]) -> str:
    if not 1 <= len(candidate_ids) <= 50:
        raise ValueError("provide between 1 and 50 candidate ids")
    if len(candidate_ids) != len(set(candidate_ids)) or any(
        not isinstance(value, int) or isinstance(value, bool) or value < 1
        for value in candidate_ids
    ):
        raise ValueError("candidate ids must be unique positive integers")
    return ",".join(str(value) for value in candidate_ids)


def _require_ambiguous_mutations(settings: Settings, confirm: bool) -> None:
    if not confirm:
        raise ValueError("confirm must be true")
    if not settings.allow_ambiguous_mutations:
        raise PermissionError(
            "ambiguous mutations are disabled locally; set "
            "MANGALIBRE_OPS_ALLOW_AMBIGUOUS_MUTATIONS=true"
        )


async def requeue_ambiguous(settings: Settings, runner: Runner,
                            confirm: bool) -> dict[str, object]:
    _require_ambiguous_mutations(settings, confirm)
    return _result(
        "ambiguous_requeue",
        await runner.run("ambiguous-requeue", timeout=600),
    )


async def resolve_ambiguous(settings: Settings, runner: Runner, *,
                            candidate_ids: list[int], action: str,
                            title_id: int | None, confirm: bool) -> dict[str, object]:
    _require_ambiguous_mutations(settings, confirm)
    if action not in {"link", "create", "skip"}:
        raise ValueError("action must be link, create or skip")
    if action == "link" and (not isinstance(title_id, int) or isinstance(title_id, bool)
                             or title_id < 1):
        raise ValueError("link requires a positive title_id")
    if action != "link" and title_id is not None:
        raise ValueError("title_id is accepted only for link")
    return _result(
        "ambiguous_resolve",
        await runner.run(
            "ambiguous-resolve", _candidate_csv(candidate_ids), action,
            str(title_id or 0), timeout=300,
        ),
    )


async def merge_link_ambiguous(settings: Settings, runner: Runner, *,
                               candidate_ids: list[int], keep_id: int,
                               drop_id: int, confirm: bool) -> dict[str, object]:
    _require_ambiguous_mutations(settings, confirm)
    if (not isinstance(keep_id, int) or isinstance(keep_id, bool) or keep_id < 1
            or not isinstance(drop_id, int) or isinstance(drop_id, bool) or drop_id < 1
            or keep_id == drop_id):
        raise ValueError("keep_id and drop_id must be different positive integers")
    return _result(
        "ambiguous_merge_link",
        await runner.run(
            "ambiguous-merge-link", _candidate_csv(candidate_ids),
            str(keep_id), str(drop_id), timeout=600,
        ),
    )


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
