from __future__ import annotations

import logging
import urllib.error
import urllib.request

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from .config import Settings
from .runner import RemoteCommandError, SshRunner
from . import workflows


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
mcp = MCPServer("mangalibre-ops")


def _context() -> tuple[Settings, SshRunner]:
    settings = Settings.from_env()
    return settings, SshRunner(settings)


def _safe_error(exc: Exception) -> dict[str, object]:
    if isinstance(exc, RemoteCommandError):
        return {"ok": False, "operation": exc.operation, "error": str(exc),
                "exit_code": exc.result.exit_code, "stdout": exc.result.stdout,
                "stderr": exc.result.stderr, "truncated": exc.result.truncated}
    return {"ok": False, "error": str(exc), "error_type": type(exc).__name__}


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_status() -> dict[str, object]:
    """Inspect remote Git state, production Compose services, and disk usage. Read-only."""
    try:
        settings, runner = _context()
        return await workflows.get_status(settings, runner)
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
def mangalibre_health() -> dict[str, object]:
    """Fetch the configured public HTTPS /api/health endpoint. Read-only."""
    try:
        settings = Settings.from_env()
        request = urllib.request.Request(
            settings.health_url, headers={"User-Agent": "mangalibre-ops-mcp/0.1"}
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read(settings.max_output_chars).decode("utf-8", errors="replace")
            return {"ok": True, "status": response.status, "body": body}
    except (ValueError, urllib.error.URLError, TimeoutError) as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_logs(service: str, tail: int = 200) -> dict[str, object]:
    """Read bounded logs for one allowlisted production Compose service."""
    try:
        settings, runner = _context()
        return await workflows.get_logs(settings, runner, service, tail)
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_db_report(report: str) -> dict[str, object]:
    """Run one predefined, read-only PostgreSQL report; arbitrary SQL is rejected."""
    try:
        settings, runner = _context()
        return await workflows.get_db_report(settings, runner, report)
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_moderation_queue(page: int = 1, limit: int = 10,
                                      status: str = "quarantined",
                                      query: str = "") -> dict[str, object]:
    """List moderation titles with evidence, metadata, cover URL, and sources."""
    try:
        settings, runner = _context()
        return await workflows.get_moderation_queue(
            settings, runner, page=page, limit=limit, status=status, query=query,
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
))
async def mangalibre_moderation_decide(
    title_id: int, action: str, expected_status: str,
    confirm_title_id: int, confirm: bool = False,
    content_rating: str | None = None,
) -> dict[str, object]:
    """Approve, block, or recheck one reviewed title with stale-state protection."""
    try:
        settings, runner = _context()
        return await workflows.decide_moderation(
            settings, runner, title_id=title_id, action=action,
            expected_status=expected_status, confirm_title_id=confirm_title_id,
            confirm=confirm, content_rating=content_rating,
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_parser_issues(
    state: str = "open", limit: int = 50
) -> dict[str, object]:
    """List GitHub issues carrying the parser-error label. Read-only."""
    try:
        settings = Settings.from_env()
        return await workflows.list_parser_issues(settings, state=state, limit=limit)
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_parser_issue(
    issue_number: int, comments_limit: int = 100
) -> dict[str, object]:
    """Read one parser-error issue and its latest comments. Read-only."""
    try:
        settings = Settings.from_env()
        return await workflows.get_parser_issue(
            settings, issue_number=issue_number, comments_limit=comments_limit
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
))
async def mangalibre_parser_issue_comment(
    issue_number: int, body: str, confirm: bool = False
) -> dict[str, object]:
    """Comment on a parser-error issue after explicit confirmation."""
    try:
        settings = Settings.from_env()
        return await workflows.comment_parser_issue(
            settings, issue_number=issue_number, body=body, confirm=confirm
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True
))
async def mangalibre_parser_issue_close(
    issue_number: int, confirm: bool = False
) -> dict[str, object]:
    """Close a parser-error issue after tests and explicit confirmation."""
    try:
        settings = Settings.from_env()
        return await workflows.close_parser_issue(
            settings, issue_number=issue_number, confirm=confirm
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_ambiguous_queue(page: int = 1, limit: int = 10,
                                     source: str = "") -> dict[str, object]:
    """List scored ambiguous groups exactly as the admin queue sees them."""
    try:
        settings, runner = _context()
        return await workflows.get_ambiguous_queue(
            settings, runner, page=page, limit=limit, source=source,
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_ambiguous_requeue_preview() -> dict[str, object]:
    """Preview rows current matching rules can return to automatic import."""
    try:
        settings, runner = _context()
        return await workflows.preview_ambiguous_requeue(settings, runner)
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_ambiguous_requeue(confirm: bool = False) -> dict[str, object]:
    """Re-score the full queue and requeue only rows current rules can decide."""
    try:
        settings, runner = _context()
        return await workflows.requeue_ambiguous(settings, runner, confirm)
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
))
async def mangalibre_ambiguous_resolve(candidate_ids: list[int], action: str,
                                       title_id: int | None = None,
                                       confirm: bool = False) -> dict[str, object]:
    """Resolve one exact group by linking, creating a title, or skipping it."""
    try:
        settings, runner = _context()
        return await workflows.resolve_ambiguous(
            settings, runner, candidate_ids=candidate_ids, action=action,
            title_id=title_id, confirm=confirm,
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
))
async def mangalibre_ambiguous_merge_link(candidate_ids: list[int], keep_id: int,
                                          drop_id: int,
                                          confirm: bool = False) -> dict[str, object]:
    """Merge a duplicate pair and attach one exact ambiguous group atomically."""
    try:
        settings, runner = _context()
        return await workflows.merge_link_ambiguous(
            settings, runner, candidate_ids=candidate_ids,
            keep_id=keep_id, drop_id=drop_id, confirm=confirm,
        )
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
))
async def mangalibre_deploy_preflight(commit_sha: str) -> dict[str, object]:
    """Verify exact origin SHA, clean fast-forward state, canary evidence, services, and disk."""
    try:
        settings, runner = _context()
        return await workflows.deploy_preflight(settings, runner, commit_sha)
    except Exception as exc:
        return _safe_error(exc)


@mcp.tool(annotations=ToolAnnotations(
    readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
))
async def mangalibre_deploy(commit_sha: str,
                            confirm_commit_sha: str) -> dict[str, object]:
    """Backup PostgreSQL and deploy an exact fast-forward SHA. Explicitly disabled by default."""
    try:
        settings, runner = _context()
        return await workflows.deploy(settings, runner, commit_sha, confirm_commit_sha)
    except Exception as exc:
        logger.warning("Deploy request failed: %s", type(exc).__name__)
        return _safe_error(exc)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
