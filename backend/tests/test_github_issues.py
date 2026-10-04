import json
from types import SimpleNamespace

import httpx
import pytest

from app.services import github_issues


@pytest.fixture(autouse=True)
def clear_recent_reports():
    github_issues._recently_reported.clear()
    yield
    github_issues._recently_reported.clear()


def _settings(*, enabled=True):
    return SimpleNamespace(
        github_issues_enabled=enabled,
        GITHUB_ISSUES_REPOSITORY="Arsalansul/MangaLibre",
        GITHUB_APP_ID="5184169",
        GITHUB_APP_INSTALLATION_ID="167764685",
        GITHUB_APP_PRIVATE_KEY_BASE64="unused-in-this-test",
        GITHUB_API_BASE_URL="https://api.github.test",
        GITHUB_API_TIMEOUT_SECONDS=5.0,
    )


@pytest.mark.asyncio
async def test_parser_failure_creates_a_labeled_issue(monkeypatch):
    requests = []

    def handle(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/labels"):
            return httpx.Response(201, json={})
        return httpx.Response(201, json={"number": 42})

    client = httpx.AsyncClient(
        base_url="https://api.github.test", transport=httpx.MockTransport(handle)
    )
    monkeypatch.setattr(github_issues, "get_settings", lambda: _settings())
    monkeypatch.setattr(github_issues, "_client", client)
    monkeypatch.setattr(github_issues, "_installation_token", _token)
    try:
        sent = await github_issues.report_parser_failure(
            title_id=17367,
            source_key="mwx-mangapoisk",
            source_name="MangaPoisk",
            source_title_id="https://example.test/old",
            exc=RuntimeError("missing"),
        )
    finally:
        await client.aclose()
        github_issues._client = None

    assert sent is True
    assert [request.method for request in requests] == ["GET", "POST", "POST", "POST"]
    issue = json.loads(requests[-1].read())
    assert issue["title"] == "[Parser] #17367 · MangaPoisk"
    assert "parser-error:17367:mwx-mangapoisk" in issue["body"]


@pytest.mark.asyncio
async def test_existing_open_issue_is_not_duplicated(monkeypatch):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=[{
            "number": 42,
            "title": "An older display title",
            "body": "<!-- parser-error:17367:mwx-mangapoisk -->",
        }])

    client = httpx.AsyncClient(
        base_url="https://api.github.test", transport=httpx.MockTransport(handle)
    )
    monkeypatch.setattr(github_issues, "get_settings", lambda: _settings())
    monkeypatch.setattr(github_issues, "_client", client)
    monkeypatch.setattr(github_issues, "_installation_token", _token)
    try:
        sent = await github_issues.report_parser_failure(
            title_id=17367,
            source_key="mwx-mangapoisk",
            source_name="MangaPoisk",
            source_title_id="https://example.test/old",
            exc=RuntimeError("missing"),
        )
    finally:
        await client.aclose()
        github_issues._client = None

    assert sent is True
    assert [request.method for request in requests] == ["GET"]


@pytest.mark.asyncio
async def test_recently_created_issue_is_not_duplicated_during_api_lag(monkeypatch):
    requests = []

    def handle(request):
        requests.append(request)
        if request.method == "GET":
            # GitHub can briefly omit a newly created issue from this list.
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/labels"):
            return httpx.Response(201, json={})
        return httpx.Response(201, json={"number": 42})

    client = httpx.AsyncClient(
        base_url="https://api.github.test", transport=httpx.MockTransport(handle)
    )
    monkeypatch.setattr(github_issues, "get_settings", lambda: _settings())
    monkeypatch.setattr(github_issues, "_client", client)
    monkeypatch.setattr(github_issues, "_installation_token", _token)
    github_issues._recently_reported.clear()
    try:
        for _ in range(2):
            sent = await github_issues.report_parser_failure(
                title_id=17367,
                source_key="mwx-mangapoisk",
                source_name="MangaPoisk",
                source_title_id="https://example.test/old",
                exc=RuntimeError("missing"),
            )
            assert sent is True
    finally:
        await client.aclose()
        github_issues._client = None
        github_issues._recently_reported.clear()

    assert [request.method for request in requests] == [
        "GET", "POST", "POST", "POST"
    ]


async def _token():
    return "installation-token"
