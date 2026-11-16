import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services.mangadex_service import MangaDexService


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.raise_for_status = lambda: None

    def json(self):
        return self.payload


@pytest.mark.asyncio
async def test_request_json_retries_remote_protocol_errors(monkeypatch):
    service = MangaDexService()
    client = AsyncMock()
    request = httpx.Request("GET", "https://api.mangadex.org/manga")
    client.get.side_effect = [
        httpx.RemoteProtocolError("disconnected", request=request),
        FakeResponse({"data": [{"id": "recovered"}]}),
    ]
    service._get_client = AsyncMock(return_value=client)
    monkeypatch.setattr("app.services.mangadex_service.asyncio.sleep", AsyncMock())

    result = await service._request_json("/manga")

    assert result == {"data": [{"id": "recovered"}]}
    assert client.get.await_count == 2


@pytest.mark.asyncio
async def test_get_manga_list_sends_array_and_cursor_parameters_in_mangadex_format():
    service = MangaDexService()
    service._cache_get = AsyncMock(return_value=None)
    service._cache_set = AsyncMock()
    client = AsyncMock()
    client.get.return_value = FakeResponse({"data": [], "total": 0})
    service._get_client = AsyncMock(return_value=client)

    result = await service.get_manga_list(
        limit=50,
        offset=0,
        order={"createdAt": "asc"},
        content_rating=["safe", "suggestive"],
        created_at_since="2024-01-02T03:04:05",
        title="One Piece",
    )

    assert result == {"data": [], "total": 0}
    params = client.get.await_args.kwargs["params"]
    assert ("limit", "50") in params
    assert ("offset", "0") in params
    assert ("order[createdAt]", "asc") in params
    assert ("contentRating[]", "safe") in params
    assert ("contentRating[]", "suggestive") in params
    assert ("createdAtSince", "2024-01-02T03:04:05") in params
    assert ("title", "One Piece") in params
    assert params.count(("includes[]", "cover_art")) == 1
    assert params.count(("includes[]", "author")) == 1
    assert params.count(("includes[]", "artist")) == 1


@pytest.mark.asyncio
async def test_get_manga_list_returns_cached_payload_without_http_request():
    service = MangaDexService()
    payload = {"data": [{"id": "cached-title"}], "total": 1}
    service._cache_get = AsyncMock(return_value=json.dumps(payload))
    service._cache_set = AsyncMock()
    service._get_client = AsyncMock()

    result = await service.get_manga_list(title="cached")

    assert result == payload
    service._get_client.assert_not_awaited()
    service._cache_set.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_manga_list_falls_back_to_http_when_cached_json_is_invalid():
    service = MangaDexService()
    payload = {"data": [{"id": "fresh-title"}], "total": 1}
    service._cache_get = AsyncMock(return_value="not-json")
    service._cache_set = AsyncMock()
    client = AsyncMock()
    client.get.return_value = FakeResponse(payload)
    service._get_client = AsyncMock(return_value=client)

    result = await service.get_manga_list(title="fresh")

    assert result == payload
    client.get.assert_awaited_once()
    service._cache_set.assert_awaited_once()


def test_cache_key_depends_on_parameter_values_and_not_parameter_order():
    service = MangaDexService()
    first = [("limit", "25"), ("title", "Berserk")]
    reordered = list(reversed(first))
    different = [("limit", "25"), ("title", "Vagabond")]

    assert service._cache_key("/manga", first) == service._cache_key("/manga", reordered)
    assert service._cache_key("/manga", first) != service._cache_key("/manga", different)


@pytest.mark.asyncio
async def test_cache_failures_do_not_prevent_mangadex_request():
    service = MangaDexService()
    service._get_redis = AsyncMock(side_effect=ConnectionError("redis down"))
    payload = {"data": [{"id": "fresh-title"}], "total": 1}
    client = AsyncMock()
    client.get.return_value = FakeResponse(payload)
    service._get_client = AsyncMock(return_value=client)

    assert await service.get_manga_list(title="fresh") == payload
    client.get.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_node_is_reused_for_five_minutes():
    """Where the At-Home TTL is decided, so the number has somewhere to live.

    A node answers for about fifteen minutes. Five leaves room for the last
    page of a chapter opened just before the entry expired to finish streaming,
    and for a node that retires early. The reader never sees the node now, so
    the minute this used to be bought nothing but a lookup per minute of
    reading. `cache_ttl` stays at an hour so the `min()` is still load-bearing.
    """
    service = MangaDexService()
    service.cache_ttl = 3600
    service._cache_get_json = AsyncMock(return_value=None)
    service._cache_set = AsyncMock()
    payload = {"baseUrl": "https://uploads.example", "chapter": {"hash": "abc"}}
    service._request_json = AsyncMock(return_value=payload)

    assert await service.get_chapter_pages("chapter-1") == payload
    service._cache_set.assert_awaited_once_with(
        "mangadex:at-home:v2:chapter-1", json.dumps(payload), ttl=300
    )


# --------------------------------------------- one lookup answers the chapter
#
# The page URL a reader gets holds only the chapter id and the file name, so
# the node is resolved here, on every one of a chapter's twenty-odd image
# requests. They arrive together, and without this a cold entry -- or a Redis
# blip, which reads as a miss -- buys a lookup for each of them.

AT_HOME = {"baseUrl": "https://cmdxxx.mangadex.network",
           "chapter": {"hash": "abc", "data": ["1.png"]}}


def _cold(service):
    """A service whose cache always misses and never writes."""
    service.cache_ttl = 3600
    service._cache_get_json = AsyncMock(return_value=None)
    service._cache_set = AsyncMock()
    return service


def _gated(service, gate, calls, *, result=AT_HOME, error=None):
    """Hold every lookup open until the test says otherwise."""

    async def request_json(endpoint, params=None):
        calls.append(endpoint)
        await gate.wait()
        if error is not None:
            raise error
        return result

    service._request_json = request_json
    return calls


async def _let_them_arrive():
    """Long enough for every waiter to reach its await, short enough to run."""
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_one_at_home_lookup_answers_every_image_of_a_chapter():
    service = _cold(MangaDexService())
    gate, calls = asyncio.Event(), []
    _gated(service, gate, calls)

    waiters = [asyncio.ensure_future(service.get_chapter_pages("ch"))
               for _ in range(12)]
    await _let_them_arrive()
    gate.set()

    assert await asyncio.gather(*waiters) == [AT_HOME] * 12
    assert calls == ["/at-home/server/ch"]


@pytest.mark.asyncio
async def test_a_failed_lookup_is_asked_once_and_reaches_every_waiter():
    """A shared failure, which is the one behaviour this changes for the worse.

    Twelve independent lookups could partly succeed; twelve waiters on one get
    a single verdict. Both are a broken chapter to a reader, and the shared one
    at least recovers together -- but the exception has to survive the future
    with its type and its response intact, because the route reads
    `.response.status_code` to tell a retired chapter from an outage.
    """
    service = _cold(MangaDexService())
    request = httpx.Request("GET", "https://api.mangadex.org/at-home/server/ch")
    refused = httpx.HTTPStatusError(
        "gone", request=request, response=httpx.Response(404, request=request)
    )
    gate, calls = asyncio.Event(), []
    _gated(service, gate, calls, error=refused)

    waiters = [asyncio.ensure_future(service.get_chapter_pages("ch"))
               for _ in range(12)]
    await _let_them_arrive()
    gate.set()

    results = await asyncio.gather(*waiters, return_exceptions=True)
    assert calls == ["/at-home/server/ch"]
    for caught in results:
        assert isinstance(caught, httpx.HTTPStatusError)
        assert caught.response.status_code == 404


@pytest.mark.asyncio
async def test_a_reader_who_leaves_does_not_cancel_the_lookup_others_await():
    """Why the wait is shielded rather than a bare `await task`.

    Awaiting a task hands the waiter's cancellation to it. One reader closing
    a tab would then cancel the lookup the rest of the chapter is waiting on,
    turning the fix into a way for any single request to break the others.
    """
    service = _cold(MangaDexService())
    gate, calls = asyncio.Event(), []
    _gated(service, gate, calls)

    leaves = asyncio.ensure_future(service.get_chapter_pages("ch"))
    stays = asyncio.ensure_future(service.get_chapter_pages("ch"))
    await _let_them_arrive()
    leaves.cancel()
    await asyncio.sleep(0)
    gate.set()

    assert await stays == AT_HOME
    assert calls == ["/at-home/server/ch"]


@pytest.mark.asyncio
async def test_two_chapters_do_not_wait_on_each_other():
    """The dict is keyed per chapter, not one lock over the whole service.

    A single `asyncio.Lock` would also make the count below come out at one
    apiece, and would serialise every chapter in the process behind whichever
    lookup is slowest.
    """
    service = _cold(MangaDexService())
    gate, calls = asyncio.Event(), []
    _gated(service, gate, calls)

    waiters = [asyncio.ensure_future(service.get_chapter_pages(chapter))
               for chapter in ("one", "two")]
    await _let_them_arrive()
    # Both reached the network while the other was still held there.
    assert sorted(calls) == ["/at-home/server/one", "/at-home/server/two"]
    gate.set()
    assert await asyncio.gather(*waiters) == [AT_HOME, AT_HOME]


@pytest.mark.asyncio
async def test_no_lookup_outlives_its_entry_in_the_dict():
    """An entry left behind is a task from a dead loop handed to a later one."""
    service = _cold(MangaDexService())
    service._request_json = AsyncMock(return_value=AT_HOME)
    assert await service.get_chapter_pages("ch") == AT_HOME
    await asyncio.sleep(0)
    assert len(service._at_home) == 0

    service._request_json = AsyncMock(side_effect=httpx.ConnectTimeout("gone"))
    with pytest.raises(httpx.ConnectTimeout):
        await service.get_chapter_pages("ch")
    await asyncio.sleep(0)
    assert len(service._at_home) == 0


@pytest.mark.asyncio
async def test_a_cached_node_never_starts_a_lookup():
    """The warm path is unchanged, which is most of what this endpoint does."""
    service = MangaDexService()
    service._cache_get_json = AsyncMock(return_value=AT_HOME)
    service._cache_set = AsyncMock()
    service._request_json = AsyncMock(side_effect=AssertionError("asked At-Home"))

    assert await service.get_chapter_pages("ch") == AT_HOME
    assert len(service._at_home) == 0


@pytest.mark.asyncio
async def test_chapter_feed_is_never_read_from_or_written_to_redis():
    service = MangaDexService()
    service.cache_ttl = 3600
    service._cache_get_json = AsyncMock(return_value={"data": [{"id": "stale"}]})
    service._cache_set = AsyncMock()
    payload = {"data": [{"id": "fresh"}], "total": 1}
    service._request_json = AsyncMock(return_value=payload)

    result = await service.get_chapters("manga-1")

    assert result == payload
    service._cache_get_json.assert_not_awaited()
    service._request_json.assert_awaited_once()
    service._cache_set.assert_not_awaited()


@pytest.mark.asyncio
async def test_cover_gallery_is_fetched_once_per_page_and_attached_by_manga_id():
    service = MangaDexService()
    service._cache_get_json = AsyncMock(return_value=None)
    service._cache_set = AsyncMock()
    service._request_json = AsyncMock(side_effect=[
        {"data": [
            {"id": "manga-a", "relationships": [{
                "id": "cover-current", "type": "cover_art",
                "attributes": {"fileName": "current.jpg"},
            }]},
            {"id": "manga-b", "relationships": []},
        ]},
        {"data": [
            {"id": "cover-current", "attributes": {"fileName": "current.jpg"},
             "relationships": [{"id": "manga-a", "type": "manga"}]},
            {"id": "cover-old", "attributes": {"fileName": "old.jpg", "volume": "1"},
             "relationships": [{"id": "manga-a", "type": "manga"}]},
            {"id": "cover-b", "attributes": {"fileName": "b.jpg"},
             "relationships": [{"id": "manga-b", "type": "manga"}]},
        ], "total": 3},
    ])

    payload = await service.get_manga_list(
        ids=["manga-a", "manga-b"], include_cover_gallery=True,
    )

    assert service._request_json.await_count == 2
    assert service._request_json.await_args_list[1].args[0] == "/cover"
    cover_params = service._request_json.await_args_list[1].args[1]
    assert ("manga[]", "manga-a") in cover_params
    assert ("manga[]", "manga-b") in cover_params
    assert [r["id"] for r in payload["data"][0]["relationships"] if r["type"] == "cover_art"] == [
        "cover-current", "cover-old",
    ]
    assert payload["data"][1]["relationships"][0]["id"] == "cover-b"


@pytest.mark.asyncio
async def test_cover_gallery_failure_preserves_the_base_metadata():
    service = MangaDexService()
    base = {"data": [{"id": "manga-a", "relationships": []}]}
    service._cache_get_json = AsyncMock(return_value=None)
    service._cache_set = AsyncMock()
    service._request_json = AsyncMock(side_effect=[base, httpx.ConnectTimeout("covers down")])

    result = await service.get_manga_list(include_cover_gallery=True)

    assert result is base
    assert result["data"][0]["relationships"] == []


@pytest.mark.asyncio
async def test_chapter_feed_explicitly_includes_every_content_rating():
    """An existing adult title must not look empty and retire all its chapters."""
    service = MangaDexService()
    client = AsyncMock()
    client.get.return_value = FakeResponse({"data": [], "total": 0})
    service._get_client = AsyncMock(return_value=client)

    await service.get_chapters("adult-manga", translated_language=["en"])

    assert client.get.await_args.args == ("/manga/adult-manga/feed",)
    params = client.get.await_args.kwargs["params"]
    ratings = [value for key, value in params if key == "contentRating[]"]
    assert ratings == ["safe", "suggestive", "erotica", "pornographic"]


@pytest.mark.asyncio
async def test_the_api_never_sees_more_requests_at_once_than_it_was_promised():
    """Nothing bounded this before: only a backoff once 429 had already come.

    Every background pass asks MangaDex for five languages at a time, and the
    feed walk and the chapter sweep can be inside this service together, so
    "five at once" was as easily ten. The ceiling belongs on the service and
    not on `MangaDexChapterProvider`, because search, `sync_service`, the
    rating seed and the catalogue all hold this same instance.
    """
    service = MangaDexService()
    service._slots = asyncio.Semaphore(2)
    live = 0
    peak = 0

    async def answer(endpoint, params=None):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await asyncio.sleep(0.01)
        live -= 1
        return FakeResponse({"data": []})

    client = AsyncMock()
    client.get.side_effect = answer
    service._get_client = AsyncMock(return_value=client)

    await asyncio.gather(*(service._request_json("/manga") for _ in range(12)))

    assert client.get.await_count == 12
    assert peak == 2


@pytest.mark.asyncio
async def test_a_throttled_request_holds_its_slot_while_it_waits(monkeypatch):
    """Otherwise the backoff argues with itself.

    A caller that released its slot to sleep off a `Retry-After` would let the
    next one straight through to the endpoint that just refused, and the ones
    sleeping would come back together. Holding the slot is the whole of what
    makes a 429 cost anything.
    """
    real_sleep = asyncio.sleep
    service = MangaDexService()
    service._slots = asyncio.Semaphore(1)
    backing_off = asyncio.Event()
    carry_on = asyncio.Event()
    entered = 0

    async def answer(endpoint, params=None):
        nonlocal entered
        entered += 1
        request = httpx.Request("GET", "https://api.mangadex.org" + endpoint)
        raise httpx.HTTPStatusError(
            "too many requests", request=request,
            response=httpx.Response(429, request=request),
        )

    async def sleep(_delay):
        backing_off.set()
        await carry_on.wait()

    client = AsyncMock()
    client.get.side_effect = answer
    service._get_client = AsyncMock(return_value=client)
    monkeypatch.setattr("app.services.mangadex_service.asyncio.sleep", sleep)

    throttled = asyncio.create_task(service._request_json("/manga"))
    await backing_off.wait()
    waiting = asyncio.create_task(service._request_json("/chapter"))
    for _ in range(5):
        await real_sleep(0)

    # The second caller has not reached the API: the first is still backing off
    # and still holding the only slot.
    assert entered == 1
    assert not waiting.done()

    carry_on.set()
    with pytest.raises(httpx.HTTPStatusError):
        await throttled
    with pytest.raises(httpx.HTTPStatusError):
        await waiting
