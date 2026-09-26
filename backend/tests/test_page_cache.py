"""The page list cache, which stands between the reader and a live parse.

Every case here is about not making a chapter worse than it was without the
cache: a stale list is unreadable images, and a cached failure is a chapter that
stays shut for the whole TTL.
"""
import json
from unittest.mock import AsyncMock

import pytest

from app.services.chapter_providers.base import ChapterPages
from app.services.page_cache import PageListCache

PAGES = ("https://example.net/1.jpg", "https://example.net/2.jpg")


def _fetch(pages=PAGES, chapter_id="chapter-1"):
    return AsyncMock(return_value=ChapterPages(source_chapter_id=chapter_id, pages=pages))


@pytest.mark.asyncio
async def test_a_cached_list_is_served_without_asking_the_source():
    cache = PageListCache()
    redis = AsyncMock()
    redis.get.return_value = json.dumps(list(PAGES))
    cache._get_redis = AsyncMock(return_value=redis)
    fetch = _fetch()

    result = await cache.get_or_fetch("mangadex", "chapter-1", fetch)

    assert result.pages == PAGES
    fetch.assert_not_awaited()
    redis.get.assert_awaited_once_with("webmanga:pages:v2:mangadex:chapter-1")


@pytest.mark.asyncio
async def test_a_fetched_list_is_stored_with_a_ttl():
    """The TTL is the whole safety argument: the URLs inside expire too."""
    cache = PageListCache()
    redis = AsyncMock()
    redis.get.return_value = None
    cache._get_redis = AsyncMock(return_value=redis)

    result = await cache.get_or_fetch("mangadex", "chapter-1", _fetch())

    assert result.pages == PAGES
    set_args = redis.set.await_args
    assert set_args.args[0] == "webmanga:pages:v2:mangadex:chapter-1"
    assert json.loads(set_args.args[1]) == list(PAGES)
    assert 0 < set_args.kwargs["ex"] <= 900


@pytest.mark.asyncio
async def test_a_source_that_answered_with_nothing_is_not_cached():
    """Nothing is a failure, not a result -- caching it shuts the chapter."""
    cache = PageListCache()
    redis = AsyncMock()
    redis.get.return_value = None
    cache._get_redis = AsyncMock(return_value=redis)

    result = await cache.get_or_fetch("mangadex", "chapter-1", _fetch(pages=()))

    assert result.pages == ()
    redis.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_redis_outage_looks_like_a_miss():
    cache = PageListCache()
    cache._get_redis = AsyncMock(side_effect=ConnectionError("redis down"))
    fetch = _fetch()

    result = await cache.get_or_fetch("mangadex", "chapter-1", fetch)

    assert result.pages == PAGES
    fetch.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_key_holding_something_else_is_ignored_rather_than_served():
    cache = PageListCache()
    redis = AsyncMock()
    redis.get.return_value = '{"pages": "not a list"}'
    cache._get_redis = AsyncMock(return_value=redis)
    fetch = _fetch()

    result = await cache.get_or_fetch("mangadex", "chapter-1", fetch)

    assert result.pages == PAGES
    fetch.assert_awaited_once()


@pytest.mark.asyncio
async def test_two_sources_sharing_a_chapter_id_do_not_share_a_list():
    cache = PageListCache()
    redis = AsyncMock()
    redis.get.return_value = None
    cache._get_redis = AsyncMock(return_value=redis)

    await cache.get_or_fetch("mangadex", "chapter-1", _fetch())
    await cache.get_or_fetch("mwx-mangabuff", "chapter-1", _fetch())

    keys = [call.args[0] for call in redis.set.await_args_list]
    assert keys == [
        "webmanga:pages:v2:mangadex:chapter-1",
        "webmanga:pages:v2:mwx-mangabuff:chapter-1",
    ]
