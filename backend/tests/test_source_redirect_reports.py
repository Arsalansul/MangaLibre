import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import SourceRedirectReport as Report
from app.services import github_issues, mwx_transport, source_redirect_reports as reports
from app.services.source_failures import BlockedSourceRedirect, SourceFailure, classify
from app.vendor.mwx.engine import ParserError


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_redirect_keeps_allowlist_and_reports_only_permanent_changes(monkeypatch, status):
    seen = []
    monkeypatch.setattr(mwx_transport, "check_public_dns", lambda url: seen.append(url))

    def handle(request):
        return httpx.Response(status, headers={
            "Location": "https://MangaPoisk.dev/manga/example?private=secret",
        })

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ValueError) as caught:
            mwx_transport.fetch_public(
                client, "https://mangapoisk.net/manga/example", headers={},
                hosts=frozenset({"mangapoisk.net"}),
            )
    assert seen == ["https://mangapoisk.net/manga/example"]
    if status in (301, 308):
        error = caught.value
        assert isinstance(error, BlockedSourceRedirect)
        assert (error.from_host, error.to_host, error.status) == (
            "mangapoisk.net", "mangapoisk.dev", status,
        )
        assert "secret" not in str(error)
        assert classify(error) is SourceFailure.UNAVAILABLE
    else:
        assert not isinstance(caught.value, BlockedSourceRedirect)


@pytest.mark.asyncio
async def test_redirect_is_counted_once_per_key_and_delivery_survives_lost_reply(
    monkeypatch, tmp_path,
):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'reports.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Report.__table__.create, checkfirst=True)
        await conn.run_sync(Report.__table__.create, checkfirst=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(reports, "background_session", sessions)
    settings = SimpleNamespace(github_issues_enabled=True, GITHUB_ISSUES_REPOSITORY="owner/repo")
    monkeypatch.setattr(reports, "get_settings", lambda: settings)
    monkeypatch.setattr(github_issues, "get_settings", lambda: settings)

    async def token():
        return "mock-token"

    monkeypatch.setattr(github_issues, "_installation_token", token)
    source = "mwx-mangapoisk"
    redirect = BlockedSourceRedirect("mangapoisk.net", "mangapoisk.dev", 301)
    wrapped = ParserError("Wrapped redirect")
    wrapped.__cause__ = redirect
    await asyncio.gather(
        reports.record_blocked_redirect(source, "/read/26939/-3002357", redirect),
        reports.record_blocked_redirect(source, "/title/26939?tab=chapters", wrapped),
    )
    await reports.record_blocked_redirect(source, "/ignored", ValueError("unrelated"))
    async with sessions() as db:
        report = (await db.execute(select(Report))).scalar_one()
        assert report.occurrences == 2
        assert report.issue_number is None

    created = []
    visible = False

    def handle(request):
        if request.method == "GET":
            assert request.url.params["state"] == "all"
            if visible:
                # The issue is already closed and visible only on a later page.
                if request.url.params["page"] == "1":
                    return httpx.Response(200, json=[], headers={
                        "link": '<https://api.github.test/repos/owner/repo/issues?page=2>; rel="next"',
                    })
                return httpx.Response(200, json=[{
                    "number": 42, "state": "closed", "body": created[0]["body"],
                }])
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/labels"):
            return httpx.Response(201)
        created.append(json.loads(request.content))
        raise httpx.ReadTimeout("Lost the POST response", request=request)

    async def make_due():
        await reports._update_report(
            report, next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )

    try:
        async with httpx.AsyncClient(
            base_url="https://api.github.test", transport=httpx.MockTransport(handle),
        ) as client:
            monkeypatch.setattr(github_issues, "_client", client)
            await asyncio.gather(
                reports.drain_source_redirect_reports(), reports.drain_source_redirect_reports(),
            )
            assert len(created) == 1
            assert "parser-redirect:mwx-mangapoisk:mangapoisk.net:mangapoisk.dev" in created[0]["body"]
            await make_due()
            await reports.drain_source_redirect_reports()
            assert len(created) == 1
            visible = True
            await make_due()
            await reports.drain_source_redirect_reports()
            await reports.record_blocked_redirect(source, "/read/26939/-3002357", redirect)
            await make_due()
            await reports.drain_source_redirect_reports()
            assert len(created) == 1
        async with sessions() as db:
            reconciled = (await db.execute(select(Report))).scalar_one()
            assert (reconciled.issue_number, reconciled.occurrences) == (42, 3)
    finally:
        await engine.dispose()
