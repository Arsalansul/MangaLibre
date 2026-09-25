"""`GET /api/catalog/release/{id}/pages`, the route that opens a chapter.

It had no test at all, which is how it came to hold a pooled database
connection for the whole length of an outbound scrape: thirty readers on a
source that had stopped answering emptied the request pool, and the readers
behind them got a pool timeout rendered as a 500 instead of a chapter.

So the first thing pinned here is the session lifetime -- the route must be
done with the database before it touches the network -- and the second is that
a source which never answers ends the request anyway rather than holding it
open for as long as its own client allows.

The route opens its own session through the module-level `async_session`, so
each test monkeypatches that name; without it the route reaches whatever
DATABASE_URL the environment carries. Fixture data is committed and the fixture
session closed before the route is called, because StaticPool would otherwise
hand the route the same connection and hide the lifetime being tested.
"""
import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import catalog as api
from app.models.models import Base, LogicalChapter, SourceRelease, Title
from app.services.chapter_providers.base import ChapterPages


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _release(db, *, source_key="mwx-yagami", available=True):
    title = Title(mangadex_id="md-release", title="Title", alt_titles=[])
    logical = LogicalChapter(title=title, chapter_number="1", volume_number="")
    release = SourceRelease(
        logical_chapter=logical,
        source_key=source_key,
        source_chapter_id="chapter-1",
        language="ru",
        pages_count=2,
        is_available=available,
    )
    db.add_all([title, logical, release])
    await db.commit()
    return release.id


class _Provider:
    def __init__(self, pages=("https://cdn.test/1.png", "https://cdn.test/2.png")):
        self._pages = pages

    async def get_pages(self, source_chapter_id):
        return ChapterPages(source_chapter_id=source_chapter_id, pages=tuple(self._pages))


@pytest.fixture
def uncached(monkeypatch):
    """Take Redis out of the picture: it is not what any of this is about."""
    async def get_or_fetch(source_key, source_chapter_id, fetch):
        return await fetch()

    monkeypatch.setattr(api.page_list_cache, "get_or_fetch", get_or_fetch)


@pytest.mark.asyncio
async def test_an_available_release_answers_with_its_pages(monkeypatch, uncached):
    engine, factory = await _factory()
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: _Provider())
    try:
        async with factory() as db:
            release_id = await _release(db)
        answer = await api.get_source_release_pages(release_id)
        assert answer["pages"] == ["https://cdn.test/1.png", "https://cdn.test/2.png"]
        assert answer["total"] == 2
        # The reader identifies the chapter by the id it asked for; that used to
        # be read back off an ORM row the route no longer keeps.
        assert answer["chapter_id"] == str(release_id)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_retired_release_is_404(monkeypatch, uncached):
    engine, factory = await _factory()
    monkeypatch.setattr(api, "async_session", factory)
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: _Provider())
    try:
        async with factory() as db:
            release_id = await _release(db, available=False)
        with pytest.raises(HTTPException) as failure:
            await api.get_source_release_pages(release_id)
        assert failure.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_release_from_a_source_this_build_dropped_is_404(monkeypatch, uncached):
    """Stored by a source no longer registered: nothing here can read it."""
    engine, factory = await _factory()
    monkeypatch.setattr(api, "async_session", factory)

    def get(key):
        raise LookupError(key)

    monkeypatch.setattr(api.chapter_provider_registry, "get", get)
    try:
        async with factory() as db:
            release_id = await _release(db, source_key="mwx-retired")
        with pytest.raises(HTTPException) as failure:
            await api.get_source_release_pages(release_id)
        assert failure.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_source_that_fails_is_502_not_500(monkeypatch, uncached):
    engine, factory = await _factory()
    monkeypatch.setattr(api, "async_session", factory)

    class _Broken:
        async def get_pages(self, source_chapter_id):
            raise httpx.ConnectError("source is down")

    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: _Broken())
    try:
        async with factory() as db:
            release_id = await _release(db)
        with pytest.raises(HTTPException) as failure:
            await api.get_source_release_pages(release_id)
        assert failure.value.status_code == 502
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_source_that_never_answers_is_502_rather_than_a_held_request(
        monkeypatch, uncached):
    """A source that accepts the connection and then says nothing is the shape
    that caused the outage, and it is the one no error path catches: without a
    bound the request lives as long as the provider's own client allows.

    The timeout is shortened here rather than waited out -- twelve seconds is
    the route's number, and what this pins is that there is one.
    """
    engine, factory = await _factory()
    monkeypatch.setattr(api, "async_session", factory)
    started = asyncio.Event()

    class _Silent:
        async def get_pages(self, source_chapter_id):
            started.set()
            await asyncio.sleep(3600)

    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: _Silent())

    async def brief(awaitable, timeout):
        assert timeout == 12, "the route stopped bounding the provider call"
        return await asyncio.wait_for(awaitable, 0.2)

    # Only the name `asyncio` as catalog.py sees it, not the module itself: a
    # patched stdlib would reach every other coroutine alive in this loop.
    monkeypatch.setattr(api, "asyncio", SimpleNamespace(
        wait_for=brief, TimeoutError=asyncio.TimeoutError,
    ))
    try:
        async with factory() as db:
            release_id = await _release(db)
        with pytest.raises(HTTPException) as failure:
            await asyncio.wait_for(api.get_source_release_pages(release_id), 5)
        assert failure.value.status_code == 502
        assert started.is_set()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_database_is_released_before_the_source_is_asked(monkeypatch, uncached):
    """The whole point of the change, stated as a test.

    While the provider is being waited on, the route must be holding no session
    of its own. A session left open here is a pooled connection spent waiting on
    somebody else's website, which is exactly how thirty readers emptied a pool
    of thirty.
    """
    engine, factory = await _factory()
    live = set()

    class _Counted:
        def __init__(self):
            self._session = factory()

        async def __aenter__(self):
            live.add(id(self))
            return await self._session.__aenter__()

        async def __aexit__(self, *exc):
            live.discard(id(self))
            return await self._session.__aexit__(*exc)

    monkeypatch.setattr(api, "async_session", _Counted)
    open_while_fetching = []

    class _Watching:
        async def get_pages(self, source_chapter_id):
            open_while_fetching.append(len(live))
            return ChapterPages(source_chapter_id=source_chapter_id, pages=("p",))

    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: _Watching())
    try:
        async with factory() as db:
            release_id = await _release(db)
        await api.get_source_release_pages(release_id)
        assert open_while_fetching == [0]
    finally:
        await engine.dispose()
