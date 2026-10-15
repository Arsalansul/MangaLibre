"""`GET /api/catalog/chapter/{id}/pages`, the other route that opens a chapter.

Its neighbour `get_source_release_pages` has been bounded and tested since the
outage that made it necessary. This one was left calling the same page list
cache with nothing around it at all -- no deadline, and no `except` of any
kind, so an unreachable source reached the reader as a 500.

What that cost is worse here than next door. `frontend/src/app/read/...` awaits
this call while the page is server rendered, so a source that accepts the
connection and then says nothing does not fail a background request -- it holds
the render, and the reader looks at an empty tab for as long as the provider's
own deadline allows, which is ninety seconds for an MWX walk.

The route is called directly rather than through a client, as the house does
elsewhere, and needs no database: it reads its provider from a setting.
"""
import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.api import catalog as api
from app.services.chapter_providers.base import ChapterPages


class _Provider:
    key = "mangadex"

    async def get_pages(self, chapter_id):
        return ChapterPages(source_chapter_id=chapter_id, pages=("a.png", "b.png"))


@pytest.fixture
def uncached(monkeypatch):
    """Take Redis out of the picture: it is not what any of this is about."""
    async def get_or_fetch(source_key, chapter_id, fetch):
        return await fetch()

    monkeypatch.setattr(api.page_list_cache, "get_or_fetch", get_or_fetch)
    async def visible(_chapter_id):
        return True

    monkeypatch.setattr(api, "_legacy_chapter_is_public", visible)


@pytest.mark.asyncio
async def test_a_working_source_answers_with_its_pages(monkeypatch, uncached):
    """The baseline, so the three failures below are not vacuously green."""
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: _Provider())

    answer = await api.get_chapter_pages("chapter-1")

    assert answer["pages"] == ["a.png", "b.png"]
    assert answer["total"] == 2
    assert answer["chapter_id"] == "chapter-1"


@pytest.mark.asyncio
async def test_a_source_that_fails_is_502_not_500(monkeypatch, uncached):
    class _Broken:
        key = "mangadex"

        async def get_pages(self, chapter_id):
            raise httpx.ConnectError("source is down")

    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: _Broken())

    with pytest.raises(HTTPException) as failure:
        await api.get_chapter_pages("chapter-1")

    assert failure.value.status_code == 502


@pytest.mark.asyncio
async def test_a_source_that_never_answers_is_502_rather_than_a_held_render(
        monkeypatch, uncached):
    """The defect this file was written for.

    A source that accepts the connection and then says nothing is the one shape
    no error path catches, because nothing is raised. The bound is shortened
    here rather than waited out -- twelve seconds is the route's number, and
    what this pins is that the route has one at all.
    """
    started = asyncio.Event()

    class _Silent:
        key = "mangadex"

        async def get_pages(self, chapter_id):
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

    with pytest.raises(HTTPException) as failure:
        await asyncio.wait_for(api.get_chapter_pages("chapter-1"), 5)

    assert failure.value.status_code == 502
    assert started.is_set()


@pytest.mark.asyncio
async def test_a_misconfigured_provider_setting_says_which_setting(
        monkeypatch, uncached, caplog):
    """Not a 404, and not a traceback.

    The neighbouring route reads its key off a stored row, so an unregistered
    key there means the chapter is gone: 404. Here the key is `CHAPTER_PROVIDER`
    from the environment, so nothing is missing and every reader on the site is
    getting this at once. What ends the incident is the name of the setting, so
    the name has to be in the log -- a bare 500 sends the operator to a stack
    trace that says `LookupError` and nothing about where the value came from.
    """
    def get(key):
        raise LookupError(key)

    monkeypatch.setattr(api.chapter_provider_registry, "get", get)

    with caplog.at_level("ERROR"):
        with pytest.raises(HTTPException) as failure:
            await api.get_chapter_pages("chapter-1")

    assert failure.value.status_code == 503
    assert "CHAPTER_PROVIDER" in caplog.text
