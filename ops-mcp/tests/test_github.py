import asyncio

import httpx
import pytest

from mangalibre_ops_mcp.config import Settings
from mangalibre_ops_mcp.github import GitHubParserIssues


def configured(tmp_path, *, allow_mutations=False):
    key = tmp_path / "app.pem"
    key.write_text("unused", encoding="utf-8")
    return Settings(
        ssh_host="prod",
        github_repository="Arsalansul/MangaLibre",
        github_app_id="5184169",
        github_app_installation_id="167764685",
        github_app_private_key_file=str(key),
        allow_github_mutations=allow_mutations,
    )


async def token():
    return "installation-token"


def test_lists_only_parser_issues(tmp_path):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=[
            {
                "number": 7,
                "title": "parser",
                "state": "open",
                "labels": [{"name": "parser-error"}],
                "body": "failure",
            },
            {
                "number": 8,
                "title": "other",
                "state": "open",
                "labels": [{"name": "bug"}],
            },
            {
                "number": 9,
                "title": "pull request",
                "labels": [{"name": "parser-error"}],
                "pull_request": {},
            },
        ])

    async def run():
        async with GitHubParserIssues(
            configured(tmp_path), transport=httpx.MockTransport(handle)
        ) as github:
            github._installation_token = token
            return await github.list(state="open", limit=50)

    issues = asyncio.run(run())
    assert [issue["number"] for issue in issues] == [7]
    assert requests[0].url.params["labels"] == "parser-error"
    assert requests[0].headers["Authorization"] == "Bearer installation-token"


def test_comment_and_close_reject_non_parser_issue(tmp_path):
    def handle(request):
        return httpx.Response(200, json={
            "number": 8,
            "state": "open",
            "labels": [{"name": "bug"}],
        })

    async def run():
        async with GitHubParserIssues(
            configured(tmp_path), transport=httpx.MockTransport(handle)
        ) as github:
            github._installation_token = token
            await github.comment(8, "fixed")

    with pytest.raises(ValueError, match="not a parser-error"):
        asyncio.run(run())


def test_comment_and_close_use_bounded_issue_endpoints(tmp_path):
    requests = []

    def handle(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={
                "number": 7,
                "state": "open",
                "labels": [{"name": "parser-error"}],
            })
        if request.method == "POST":
            return httpx.Response(201, json={"id": 12, "html_url": "https://example/12"})
        return httpx.Response(200, json={"number": 7, "state": "closed"})

    async def run():
        async with GitHubParserIssues(
            configured(tmp_path), transport=httpx.MockTransport(handle)
        ) as github:
            github._installation_token = token
            comment = await github.comment(7, "fixed in abc")
            closed = await github.close(7)
            return comment, closed

    comment, closed = asyncio.run(run())
    assert comment["comment_id"] == 12
    assert closed == {"number": 7, "state": "closed", "already_closed": False}
    assert [(request.method, request.url.path) for request in requests] == [
        ("GET", "/repos/Arsalansul/MangaLibre/issues/7"),
        ("POST", "/repos/Arsalansul/MangaLibre/issues/7/comments"),
        ("GET", "/repos/Arsalansul/MangaLibre/issues/7"),
        ("PATCH", "/repos/Arsalansul/MangaLibre/issues/7"),
    ]
