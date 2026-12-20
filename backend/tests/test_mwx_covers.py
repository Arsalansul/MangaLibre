"""The MWX cover route, called directly the way the rest of this suite does it.

The interesting behaviour is which mapping is chosen and what the response
promises about freshness; neither shows better through a request round trip.

The route opens its own session through the module-level `async_session`, so
every test here has to monkeypatch that name. Without it the route would not
fail loudly -- it would reach whatever DATABASE_URL the environment carries and
produce a plausible-looking 404 from a database with no tables in it.

Fixture data is created and the fixture session closed *before* the route is
called. These engines use StaticPool over in-memory SQLite, which hands the same
connection to every checkout, so a route called from inside an open fixture
session would silently share its transaction and pass for the wrong reason.
"""
import asyncio
from io import BytesIO

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import mwx as api
from app.core.config import Settings
from app.models.models import Base, SourceTitleMapping, Title
from app.services.chapter_providers.base import SourceLimits
from app.services.chapter_providers.mwx import MwxChapterProvider, build_mwx_providers

SPEC = {"parser": "yagami", "name": "Yagami", "language": "ru", "html_hosts": ["read.yagami.me"],
        "image_hosts": ["read.yagami.me"], "cover_hosts": ["read.yagami.me"], "enabled": True}


def png():
    out = BytesIO()
    Image.new("RGB", (2, 3)).save(out, format="PNG")
    return out.getvalue()


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _title(db, *, snapshots):
    title = Title(mangadex_id="md-cover", title="Title", alt_titles=[])
    db.add(title)
    await db.flush()
    for source_key, snapshot in snapshots:
        db.add(SourceTitleMapping(
            title_id=title.id, source_key=source_key,
            source_title_id=f"https://read.yagami.me/{source_key}",
            metadata_snapshot=snapshot,
        ))
    await db.commit()
    return title


@pytest.mark.asyncio
async def test_cover_route_skips_a_mapping_with_no_cover(monkeypatch):
    engine, factory = await _factory()
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=2)
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    asked = []

    async def fetch_cover(url, title_url):
        asked.append(url)
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-mangapoisk", {}),
                ("mwx-yagami", {"cover_image": "https://read.yagami.me/cover.png"}),
            ])
            title_id = title.id
        response = await api.mwx_cover(title_id)
        assert response.body == png()
        assert asked == ["https://read.yagami.me/cover.png"]
        # Pinned deliberately: nginx is told to ignore this header and hold the
        # body for a week instead (nginx/includes/app.conf), because a refresh
        # pass can replace the cover behind this unchanged path. Anyone raising
        # it here has to read that block first.
        assert response.headers["cache-control"] == "public, max-age=3600"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cover_route_can_pin_the_cover_to_one_source(monkeypatch):
    engine, factory = await _factory()
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=2)
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    asked = []

    async def fetch_cover(url, title_url):
        asked.append((url, title_url))
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-first", {"cover_image": "https://read.yagami.me/first.png"}),
                ("mwx-second", {"cover_image": "https://read.yagami.me/second.png"}),
            ])
            title_id = title.id

        response = await api.mwx_cover(title_id, source="mwx-second")

        assert response.body == png()
        assert asked == [(
            "https://read.yagami.me/second.png",
            "https://read.yagami.me/mwx-second",
        )]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cover_route_is_404_when_no_source_has_one(monkeypatch):
    engine, factory = await _factory()
    monkeypatch.setattr(api, "async_session", factory)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[("mwx-yagami", {})])
            title_id = title.id
        with pytest.raises(HTTPException) as failure:
            await api.mwx_cover(title_id)
        assert failure.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["static2.mangapoisk.me", "static3.mangapoisk.net", "static2.mangapoisk.dev"])
async def test_mangapoisk_cover_route_normalizes_saved_host_before_validation(monkeypatch, host):
    engine, factory = await _factory()
    provider = next(p for p in build_mwx_providers() if p.parser == "mangapoisk")
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    expected = f"https://{host.split('.')[0]}.mangapoisk.dev/posters/123/cover.jpg"
    asked = []

    async def fetch_cover(url, title_url):
        asked.append(url)
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-mangapoisk", {"cover_image": f"https://{host}/posters/123/cover.jpg"}),
            ])
            title_id = title.id
        response = await api.mwx_cover(title_id)
        assert response.body == png()
        assert asked == [expected]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_cover_from_an_unlisted_host_is_a_cacheable_404(monkeypatch):
    """A host this source does not serve covers from is a verdict, not an outage.

    502 is not cacheable, so the catalogue would ask the backend for the same
    rejected row on every page view; 404 is held for ten minutes. The verdict is
    also reached without the source's image budget, which the held slot proves:
    with image=1 taken, a route that queued for it would time out instead.
    """
    engine, factory = await _factory()
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=1)
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)

    async def fetch_cover(url, title_url):
        raise AssertionError("a rejected host must never be fetched")

    monkeypatch.setattr(provider, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-yagami", {"cover_image": "https://read.yagami.me.evil.test/cover.png"}),
            ])
            title_id = title.id
        async with provider.limits.image_slots:
            with pytest.raises(HTTPException) as failure:
                await asyncio.wait_for(api.mwx_cover(title_id), 2)
        assert failure.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.parametrize("status, expected", [(404, 404), (410, 404), (403, 502), (500, 502)])
@pytest.mark.asyncio
async def test_a_cover_the_source_dropped_stops_costing_a_request_per_visitor(
        status, expected, monkeypatch):
    """A cover that is gone is as permanent as a rejected host, so it is a 404
    that nginx holds. A 403 or a 500 may be the source having a bad minute and
    stays a 502, which is what proxy_cache_use_stale exists to cover."""
    engine, factory = await _factory()
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=2)
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)

    async def fetch_cover(url, title_url):
        request = httpx.Request("GET", url)
        raise httpx.HTTPStatusError("gone", request=request,
                                    response=httpx.Response(status, request=request))

    monkeypatch.setattr(provider, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-yagami", {"cover_image": "https://read.yagami.me/cover.png"}),
            ])
            title_id = title.id
        with pytest.raises(HTTPException) as failure:
            await api.mwx_cover(title_id)
        assert failure.value.status_code == expected
    finally:
        await engine.dispose()


def test_thread_pool_must_outsize_the_image_ceiling():
    with pytest.raises(ValueError, match="BLOCKING_THREAD_POOL_SIZE"):
        Settings(BLOCKING_THREAD_POOL_SIZE=32, MWX_IMAGE_CONCURRENCY=32)


@pytest.mark.asyncio
async def test_a_disabled_source_does_not_hide_a_working_siblings_cover(monkeypatch):
    """Disabling a source must not take the title's cover down with it.

    The pick used to be "first mapping that has a cover_image", registered or
    not. A disabled source that happened to sort first therefore answered 404 --
    which nginx holds for ten minutes -- while a sibling on the same title had a
    perfectly good cover one row away.
    """
    engine, factory = await _factory()
    sibling = MwxChapterProvider({**SPEC, "parser": "mangapoisk", "name": "MangaPoisk",
                                  "html_hosts": ["mangapoisk.dev"],
                                  "image_hosts": ["static2.mangapoisk.dev"],
                                  "cover_hosts": ["static2.mangapoisk.dev"]})
    sibling.limits = SourceLimits.create(html=2, image=2)
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))

    def get(key):
        if key == "mwx-yagami":
            raise LookupError(key)
        return sibling

    monkeypatch.setattr(api.chapter_provider_registry, "get", get)
    asked = []

    async def fetch_cover(url, title_url):
        asked.append(url)
        return png(), url, "image/png"

    monkeypatch.setattr(sibling, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-yagami", {"cover_image": "https://read.yagami.me/cover.png"}),
                ("mwx-mangapoisk", {"cover_image": "https://static2.mangapoisk.me/cover.png"}),
            ])
            title_id = title.id
        response = await api.mwx_cover(title_id)
        assert response.body == png()
        assert asked == ["https://static2.mangapoisk.dev/cover.png"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_cover_pick_does_not_depend_on_row_order(monkeypatch):
    """The sibling that wins is the one that sorts first, not the one the
    database happened to hand back first.

    The route selects columns now, and the pick reads as "first row with a
    usable cover". That sentence only means something if the order is stated,
    which is what the ORDER BY in the route is for -- this test is what stops a
    later edit from dropping it and rediscovering the coin flip in production.
    """
    engine, factory = await _factory()
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=2)
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    asked = []

    async def fetch_cover(url, title_url):
        asked.append(url)
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_cover", fetch_cover)
    try:
        async with factory() as db:
            title = await _title(db, snapshots=[
                ("mwx-yagami", {"cover_image": "https://read.yagami.me/first.png"}),
                ("mwx-mangapoisk", {"cover_image": "https://read.yagami.me/second.png"}),
            ])
            title_id = title.id
        await api.mwx_cover(title_id)
        assert asked == ["https://read.yagami.me/first.png"]
    finally:
        await engine.dispose()
