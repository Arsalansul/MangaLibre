"""Create one deduplicated GitHub issue for a terminal parser failure."""
from __future__ import annotations

import asyncio
import base64
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from jose import jwt

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_client: Optional[httpx.AsyncClient] = None
_client_lock = asyncio.Lock()
_report_lock = asyncio.Lock()
_installation_token_value = ""
_installation_token_until = 0.0
_recently_reported: dict[str, float] = {}
_RECENT_REPORT_TTL_SECONDS = 5 * 60


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        async with _client_lock:
            if _client is None:
                settings = get_settings()
                _client = httpx.AsyncClient(
                    base_url=settings.GITHUB_API_BASE_URL.rstrip("/"),
                    timeout=settings.GITHUB_API_TIMEOUT_SECONDS,
                    headers={
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                )
    return _client


async def close_client() -> None:
    global _client, _installation_token_value, _installation_token_until
    if _client is not None:
        await _client.aclose()
    _client = None
    _installation_token_value = ""
    _installation_token_until = 0.0
    _recently_reported.clear()


async def _installation_token() -> str:
    global _installation_token_value, _installation_token_until
    if _installation_token_value and time.monotonic() < _installation_token_until:
        return _installation_token_value

    settings = get_settings()
    private_key = base64.b64decode(
        settings.GITHUB_APP_PRIVATE_KEY_BASE64.strip(), validate=True
    ).decode("utf-8")
    now = datetime.now(timezone.utc)
    app_jwt = jwt.encode(
        {
            "iat": int((now - timedelta(seconds=60)).timestamp()),
            "exp": int((now + timedelta(minutes=9)).timestamp()),
            "iss": settings.GITHUB_APP_ID.strip(),
        },
        private_key,
        algorithm="RS256",
    )
    client = await _get_client()
    response = await client.post(
        f"/app/installations/{settings.GITHUB_APP_INSTALLATION_ID.strip()}/access_tokens",
        headers={"Authorization": f"Bearer {app_jwt}"},
    )
    response.raise_for_status()
    _installation_token_value = response.json()["token"]
    # GitHub installation tokens currently last an hour. Refresh early and do
    # not depend on parsing its wall-clock timestamp.
    _installation_token_until = time.monotonic() + 50 * 60
    return _installation_token_value


def _body(*, title_id: int, source_key: str, source_name: str,
          source_title_id: str, exc: Exception) -> str:
    fingerprint = f"parser-error:{title_id}:{source_key}"
    return "\n".join([
        f"<!-- {fingerprint} -->",
        "Автоматическое обновление глав остановлено.",
        "",
        f"- **Title:** #{title_id}",
        f"- **Source:** {source_name} (`{source_key}`)",
        f"- **Source URL:** {source_title_id}",
        f"- **Error:** `{type(exc).__name__}: {exc}`",
        f"- **Page:** `/title/{title_id}?tab=chapters`",
        f"- **Observed at:** {datetime.now(timezone.utc).isoformat()}",
    ])


async def _ensure_label(client: httpx.AsyncClient, repository: str,
                        headers: dict[str, str], *, name: str,
                        color: str, description: str) -> None:
    response = await client.post(
        f"/repos/{repository}/labels",
        json={"name": name, "color": color, "description": description},
        headers=headers,
    )
    # 422 means the label already exists. Every other refusal is useful: an
    # issue without its queue label is effectively invisible to automation.
    if response.status_code not in (201, 422):
        response.raise_for_status()


async def deliver_source_redirect(
    *, source_key: str, from_host: str, to_host: str, status: int, example_path: str,
    post_started: bool, mark_post_started: Callable[[bool], Awaitable[None]],
) -> int | None:
    """Reconcile against open and closed issues before any POST."""
    repository = get_settings().GITHUB_ISSUES_REPOSITORY.strip()
    client = await _get_client()
    headers = {"Authorization": f"Bearer {await _installation_token()}"}
    path = f"/repos/{repository}/issues"
    marker = f"<!-- parser-redirect:{source_key}:{from_host}:{to_host} -->"
    params = {"state": "all", "labels": f"source:{source_key}", "per_page": 100}
    page = 1
    while True:
        response = await client.get(path, params={**params, "page": page}, headers=headers)
        response.raise_for_status()
        issues = response.json()
        for issue in issues:
            if "pull_request" not in issue and marker in (issue.get("body") or ""):
                return int(issue["number"])
        if "next" not in response.links:
            break
        page += 1
    if post_started:
        # A previous POST may have succeeded even if the answer never reached
        # us. Reconcile on later passes without risking a duplicate POST.
        return None

    await _ensure_label(
        client, repository, headers, name="parser-error", color="d73a4a",
        description="Terminal parser failure reported by production",
    )
    await _ensure_label(
        client, repository, headers, name=f"source:{source_key}", color="5319e7",
        description=f"Parser source {source_key}",
    )
    await mark_post_started(True)
    try:
        response = await client.post(path, headers=headers, json={
            "title": f"[Parser] {source_key} · {from_host} → {to_host}",
            "body": (
                f"{marker}\n"
                f"Источник вернул HTTP {status}: `{from_host}` → `{to_host}`.\n"
                "Новый домен отсутствует в списке разрешённых.\n\n"
                f"Пример в MangaLibre: `{example_path}`."
            ),
            "labels": ["parser-error", f"source:{source_key}"],
        })
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        # These failures occur before the POST can be sent.
        await mark_post_started(False)
        raise
    if 400 <= response.status_code < 500 and response.status_code != 408:
        # Explicit rejection. A timeout or server-side failure can occur
        # after an issue was written, so leave those in reconciliation mode.
        await mark_post_started(False)
    response.raise_for_status()
    return int(response.json()["number"])


async def report_parser_failure(*, title_id: int, source_key: str,
                                source_name: str, source_title_id: str,
                                exc: Exception) -> bool:
    """Create an issue unless the same title/source already has one open.

    Notification failure must never replace the parser failure that triggered
    it, so this boundary logs and returns False rather than raising.
    """
    settings = get_settings()
    if not settings.github_issues_enabled:
        return False
    title = f"[Parser] #{title_id} · {source_name}"
    fingerprint = f"parser-error:{title_id}:{source_key}"
    try:
        async with _report_lock:
            now = time.monotonic()
            if _recently_reported.get(fingerprint, 0.0) > now:
                return True
            token = await _installation_token()
            client = await _get_client()
            headers = {"Authorization": f"Bearer {token}"}
            response = await client.get(
                f"/repos/{settings.GITHUB_ISSUES_REPOSITORY.strip()}/issues",
                params={"state": "open", "per_page": 100},
                headers=headers,
            )
            response.raise_for_status()
            if any(fingerprint in (issue.get("body") or "")
                   for issue in response.json() if "pull_request" not in issue):
                _recently_reported[fingerprint] = (
                    now + _RECENT_REPORT_TTL_SECONDS
                )
                return True
            repository = settings.GITHUB_ISSUES_REPOSITORY.strip()
            await _ensure_label(
                client, repository, headers,
                name="parser-error", color="d73a4a",
                description="Terminal parser failure reported by production",
            )
            await _ensure_label(
                client, repository, headers,
                name=f"source:{source_key}", color="5319e7",
                description=f"Parser source {source_key}",
            )
            response = await client.post(
                f"/repos/{repository}/issues",
                json={
                    "title": title,
                    "body": _body(
                        title_id=title_id, source_key=source_key,
                        source_name=source_name,
                        source_title_id=source_title_id,
                        exc=exc,
                    ),
                    "labels": ["parser-error", f"source:{source_key}"],
                },
                headers=headers,
            )
            response.raise_for_status()
            _recently_reported[fingerprint] = (
                time.monotonic() + _RECENT_REPORT_TTL_SECONDS
            )
            return True
    except Exception as error:
        logger.warning(
            "Parser failure could not be reported to GitHub: %s: %s",
            type(error).__name__, error,
        )
        return False
