"""The page list cache, which stands between the reader and a live parse.

Every case here is about not making a chapter worse than it was without the
cache: a stale list is unreadable images, and a cached failure is a chapter that
stays shut for the whole TTL.
"""
import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services.chapter_providers.base import ChapterPages
from app.services.page_cache import PageListCache

PAGES = ("https://example.net/1.jpg", "https://example.net/2.jpg")


def _fetch(pages=PAGES, chapter_id="chapter-1"):
    return AsyncMock(return_value=ChapterPages(source_chapter_id=chapter_id, pages=pages))


def _walk(gate, calls, *, pages=PAGES, error=None):
    """A fetch whose work survives its caller, the way an MWX walk does.

    `run_blocking` shields the worker thread, so cancelling a reader does not
    stop the walk. A plainly gated coroutine would die with its caller and
    could only prove half of this -- the half about the shield, not the half
    about where the write lives.
    """

    async def walk():
        await gate.wait()
        if error is not None:
            raise error
        return ChapterPages(source_chapter_id="chapter-1", pages=pages)

    def fetch():
        calls.append("walk")
        return asyncio.shield(asyncio.ensure_future(walk()))

    return fetch


def _cold():
    """A cache that always misses and records what it writes."""
    cache = PageListCache()
    redis = AsyncMock()
    redis.get.return_value = None
    cache._get_redis = AsyncMock(return_value=redis)
    return cache, redis


async def _let_them_arrive():
    """Long enough for every reader to reach its await, short enough to run."""
    await asyncio.sleep(0.05)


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
    # The hit never touches the dict, so the warm path -- most of what this
    # cache does -- did not grow an entry to clean up.
    assert len(cache._walks) == 0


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


# ------------------------------------------ one walk, and it outlives its reader
#
# `get_source_release_pages` bounds a reader at twelve seconds. An MWX walk runs
# to ninety in a thread `run_blocking` shields, so the walk lands either way --
# the only question is whether anybody kept the answer.

SOURCE = "mwx-unicomics"
KEY = "webmanga:pages:v2:mwx-unicomics:chapter-1"


@pytest.mark.asyncio
async def test_a_walk_that_outlives_its_reader_is_still_cached():
    """The defect, stated as an assertion.

    The write used to sit after `await fetch()` in the reader's own coroutine,
    so the twelve-second bound cancelled it along with the reader -- and threw
    away a walk that had cost up to five hundred sequential fetches.
    """
    cache, redis = _cold()
    gate, calls = asyncio.Event(), []

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(
            cache.get_or_fetch(SOURCE, "chapter-1", _walk(gate, calls)), timeout=0.05
        )
    gate.set()
    await _let_them_arrive()

    assert calls == ["walk"]
    assert redis.set.await_count == 1
    assert redis.set.await_args.args[0] == KEY


@pytest.mark.asyncio
async def test_one_walk_answers_every_reader_of_a_chapter():
    """Ten readers of a popular chapter were ten identical walks.

    They also queued behind each other on the source's two html slots while
    doing it, so the tenth reader paid for nine walks it could have shared.
    """
    cache, redis = _cold()
    gate, calls = asyncio.Event(), []
    fetch = _walk(gate, calls)

    readers = [asyncio.ensure_future(cache.get_or_fetch(SOURCE, "chapter-1", fetch))
               for _ in range(10)]
    await _let_them_arrive()
    gate.set()

    assert all(result.pages == PAGES for result in await asyncio.gather(*readers))
    assert calls == ["walk"]
    assert redis.set.await_count == 1


@pytest.mark.asyncio
async def test_a_reader_who_leaves_does_not_cancel_the_walk_others_await():
    """Why the wait is shielded rather than a bare `await task`.

    Awaiting a task hands the waiter's cancellation to it, so one reader
    closing a tab would cancel the walk every other reader is waiting on.
    """
    cache, _ = _cold()
    gate, calls = asyncio.Event(), []
    fetch = _walk(gate, calls)

    leaves = asyncio.ensure_future(cache.get_or_fetch(SOURCE, "chapter-1", fetch))
    stays = asyncio.ensure_future(cache.get_or_fetch(SOURCE, "chapter-1", fetch))
    await _let_them_arrive()
    leaves.cancel()
    await asyncio.sleep(0)
    gate.set()

    assert (await stays).pages == PAGES
    assert calls == ["walk"]


@pytest.mark.asyncio
async def test_a_walk_that_fails_is_asked_once_and_reaches_every_reader():
    """The behaviour this trades away, and why the trade is the good half.

    A failure is now shared: three readers get one verdict where they used to
    get three independent chances at one. It is one walk long rather than one
    TTL long, though -- nothing is cached, the entry goes the moment the walk
    ends, and the next reader starts fresh. The exception has to stay in the
    route's 502 tuple on the way through.
    """
    cache, redis = _cold()
    gate, calls = asyncio.Event(), []
    fetch = _walk(gate, calls, error=httpx.ConnectError("source down"))

    readers = [asyncio.ensure_future(cache.get_or_fetch(SOURCE, "chapter-1", fetch))
               for _ in range(3)]
    await _let_them_arrive()
    gate.set()

    results = await asyncio.gather(*readers, return_exceptions=True)
    assert all(isinstance(caught, httpx.ConnectError) for caught in results)
    assert calls == ["walk"]
    redis.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_two_chapters_do_not_wait_on_each_other():
    """A guard rather than a discriminator: it passes before the change too.

    What it catches is the wrong shape of the fix -- one lock over the whole
    cache, which would make the test above pass while serialising every
    chapter in the process behind the slowest walk.
    """
    cache, _ = _cold()
    gate, calls = asyncio.Event(), []
    fetch = _walk(gate, calls)

    readers = [asyncio.ensure_future(cache.get_or_fetch(SOURCE, chapter, fetch))
               for chapter in ("chapter-1", "chapter-2")]
    await _let_them_arrive()
    # Both reached the source while the other was still held there.
    assert calls == ["walk", "walk"]
    gate.set()
    assert len(await asyncio.gather(*readers)) == 2


@pytest.mark.asyncio
async def test_no_walk_outlives_its_entry_in_the_dict():
    """Structural: an entry left behind is a task from a dead loop.

    The done callback is a `call_soon`, so the yield below is load-bearing.
    """
    cache, _ = _cold()
    await cache.get_or_fetch(SOURCE, "chapter-1", _fetch())
    await asyncio.sleep(0)
    assert len(cache._walks) == 0

    failing = AsyncMock(side_effect=httpx.ConnectError("source down"))
    with pytest.raises(httpx.ConnectError):
        await cache.get_or_fetch(SOURCE, "chapter-1", failing)
    await asyncio.sleep(0)
    assert len(cache._walks) == 0
