"""Where a chapter synchronisation can be started from, and by whom.

`POST /api/catalog/{title_id}/chapters/sync` used to be a second entry point
for this, with no authenticating dependency at all. It took a request-scoped
session through `Depends(get_db)`, stamped `chapters_refreshed_at` on the
mapping -- so the transaction it held was a *write* one, holding the row lock
too -- and only then went out to the source. FastAPI keeps a `yield` dependency
alive until the handler returns, so the pooled connection was held for the
whole scrape, and the scrape has no deadline of its own: MWX caps a single
operation at sixty seconds, but `sync_provider_releases` gathers one of those
per language and each pages through its own results. Thirty anonymous callers
therefore emptied a request pool of thirty, which is the defect 64ef240 and
348f225 took out of the reader routes and the import button.

The first test below pins the absence as a property rather than as a path: any
write route under `/api/catalog`, however spelled, fails it. The rest are the
first tests the surviving admin route has ever had, since it is now the only
way in and the admin screen reads its answer directly.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import admin
from app.main import app

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def test_the_catalog_surface_is_read_only():
    """Asserting on the shape rather than on one deleted path.

    A test that checked for a 404 on the exact URL would pass again the moment
    somebody re-added the same handler under a slightly different spelling,
    and it would say nothing about the next unauthenticated write bolted onto
    the catalogue. Everything under `/api/catalog` renders pages for anonymous
    readers; work that writes and calls a source belongs behind
    `get_current_admin` in `api/admin.py`, or on a background session.
    """
    writers = sorted(
        f"{sorted(route.methods & WRITE_METHODS)} {route.path}"
        for route in app.router.routes
        if getattr(route, "path", "").startswith("/api/catalog")
        and (getattr(route, "methods", None) or set()) & WRITE_METHODS
    )
    assert writers == []


@pytest.mark.parametrize("provider", [None, "mangapdf"])
@pytest.mark.asyncio
async def test_the_admin_route_forwards_the_provider_and_reports_the_count(
        provider, monkeypatch):
    """`{"synced_chapters": n}` is a contract, not an implementation detail.

    admin/sources/page.tsx reads that key and nothing else, which is also why
    the deleted route's extra `total_chapters` is not being carried over: it
    counted the legacy `Chapter` table, and every provider except MangaDex
    writes `LogicalChapter`/`SourceRelease` instead, so the number it reported
    was unrelated to the synchronisation that had just run.

    `provider=None` reaching the service unchanged is what makes this route a
    superset of the deleted one: the service then falls back to the configured
    active provider, which is all the catalogue route could ever do.
    """
    asked = []

    class _Sync:
        # The route touches the database only through this service, so there
        # is nothing for a session to do here. Should a query ever be added
        # above the call, this stand-in fails loudly rather than quietly
        # putting a pooled connection back across the scrape.
        def __init__(self, db):
            self.db = db

        async def sync_title_chapters(self, title_id, source_key=None):
            asked.append((title_id, source_key))
            return 3

    monkeypatch.setattr(admin, "SyncService", _Sync)
    answer = await admin.sync_chapters(
        7, provider=provider, current_user=SimpleNamespace(is_admin=True), db=None)

    assert answer == {"synced_chapters": 3}
    assert asked == [(7, provider)]


@pytest.mark.asyncio
async def test_a_title_this_provider_does_not_carry_is_409_not_500(monkeypatch):
    """The failure an administrator actually meets, and the one the deleted
    route answered with a 404 instead.

    An id with no mapping raises `LookupError` out of the service, and the
    admin screen renders the 409 as an instruction to confirm the match first.
    Letting it escape as a 500 would turn a normal answer into an incident.
    """
    class _Sync:
        def __init__(self, db):
            self.db = db

        async def sync_title_chapters(self, title_id, source_key=None):
            raise LookupError(f"Title {title_id} is not mapped to provider 'mangadex'")

    monkeypatch.setattr(admin, "SyncService", _Sync)
    with pytest.raises(HTTPException) as failure:
        await admin.sync_chapters(
            404404, provider=None, current_user=SimpleNamespace(is_admin=True), db=None)

    assert failure.value.status_code == 409
    assert "not mapped" in failure.value.detail
