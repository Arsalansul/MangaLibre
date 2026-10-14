from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import time
from typing import Any

import httpx
from jose import jwt

from .config import Settings


class GitHubParserIssues:
    """Narrow GitHub App client restricted to parser-error issues."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        settings.require_github()
        self.settings = settings
        self.client = httpx.AsyncClient(
            base_url=settings.github_api_base_url.rstrip("/"),
            timeout=20.0,
            transport=transport,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "mangalibre-ops-mcp/0.1",
            },
        )
        self._token = ""
        self._token_until = 0.0

    async def __aenter__(self) -> "GitHubParserIssues":
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.client.aclose()

    async def _installation_token(self) -> str:
        if self._token and time.monotonic() < self._token_until:
            return self._token
        private_key = Path(
            self.settings.github_app_private_key_file
        ).expanduser().read_text(encoding="utf-8")
        now = datetime.now(timezone.utc)
        app_jwt = jwt.encode(
            {
                "iat": int((now - timedelta(seconds=60)).timestamp()),
                "exp": int((now + timedelta(minutes=9)).timestamp()),
                "iss": self.settings.github_app_id,
            },
            private_key,
            algorithm="RS256",
        )
        response = await self.client.post(
            f"/app/installations/{self.settings.github_app_installation_id}/access_tokens",
            headers={"Authorization": f"Bearer {app_jwt}"},
        )
        response.raise_for_status()
        self._token = response.json()["token"]
        self._token_until = time.monotonic() + 50 * 60
        return self._token

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        token = await self._installation_token()
        headers = dict(kwargs.pop("headers", {}))
        headers["Authorization"] = f"Bearer {token}"
        response = await self.client.request(method, path, headers=headers, **kwargs)
        response.raise_for_status()
        return response

    @property
    def _issues_path(self) -> str:
        return f"/repos/{self.settings.github_repository}/issues"

    @staticmethod
    def _labels(issue: dict[str, Any]) -> list[str]:
        return [
            label.get("name", "") if isinstance(label, dict) else str(label)
            for label in issue.get("labels", [])
        ]

    @staticmethod
    def _clip(value: object, limit: int) -> str:
        text = str(value or "")
        return text if len(text) <= limit else text[:limit] + "\n...[truncated]"

    @classmethod
    def _summary(cls, issue: dict[str, Any]) -> dict[str, Any]:
        return {
            "number": issue.get("number"),
            "title": issue.get("title"),
            "state": issue.get("state"),
            "labels": cls._labels(issue),
            "created_at": issue.get("created_at"),
            "updated_at": issue.get("updated_at"),
            "html_url": issue.get("html_url"),
            "body": cls._clip(issue.get("body"), 12_000),
        }

    async def list(self, *, state: str, limit: int) -> list[dict[str, Any]]:
        response = await self._request(
            "GET",
            self._issues_path,
            params={
                "state": state,
                "labels": "parser-error",
                "per_page": limit,
                "sort": "updated",
                "direction": "desc",
            },
        )
        return [
            self._summary(issue)
            for issue in response.json()
            if "pull_request" not in issue and "parser-error" in self._labels(issue)
        ]

    async def get(self, number: int, *, comments_limit: int = 100) -> dict[str, Any]:
        response = await self._request("GET", f"{self._issues_path}/{number}")
        issue = response.json()
        self._require_parser_issue(issue, number)
        comments_response = await self._request(
            "GET",
            f"{self._issues_path}/{number}/comments",
            params={"per_page": comments_limit},
        )
        payload = self._summary(issue)
        payload["comments"] = [
            {
                "id": comment.get("id"),
                "user": (comment.get("user") or {}).get("login"),
                "body": self._clip(comment.get("body"), 8_000),
                "created_at": comment.get("created_at"),
                "html_url": comment.get("html_url"),
            }
            for comment in comments_response.json()
        ]
        return payload

    async def comment(self, number: int, body: str) -> dict[str, Any]:
        await self._verified_issue(number)
        response = await self._request(
            "POST", f"{self._issues_path}/{number}/comments", json={"body": body}
        )
        comment = response.json()
        return {
            "number": number,
            "comment_id": comment.get("id"),
            "html_url": comment.get("html_url"),
            "created_at": comment.get("created_at"),
        }

    async def close(self, number: int) -> dict[str, Any]:
        issue = await self._verified_issue(number)
        if issue.get("state") == "closed":
            return {"number": number, "state": "closed", "already_closed": True}
        response = await self._request(
            "PATCH", f"{self._issues_path}/{number}", json={"state": "closed"}
        )
        return {
            "number": number,
            "state": response.json().get("state"),
            "already_closed": False,
        }

    async def _verified_issue(self, number: int) -> dict[str, Any]:
        response = await self._request("GET", f"{self._issues_path}/{number}")
        issue = response.json()
        self._require_parser_issue(issue, number)
        return issue

    @classmethod
    def _require_parser_issue(cls, issue: dict[str, Any], number: int) -> None:
        if "pull_request" in issue or "parser-error" not in cls._labels(issue):
            raise ValueError(f"issue #{number} is not a parser-error issue")
