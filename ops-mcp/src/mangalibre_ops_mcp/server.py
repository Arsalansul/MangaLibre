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
