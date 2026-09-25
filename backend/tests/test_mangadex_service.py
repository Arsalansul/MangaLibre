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
async def test_chapter_page_server_uses_short_cache_ttl():
    service = MangaDexService()
    service.cache_ttl = 3600
    service._cache_get_json = AsyncMock(return_value=None)
    service._cache_set = AsyncMock()
    payload = {"baseUrl": "https://uploads.example", "chapter": {"hash": "abc"}}
    service._request_json = AsyncMock(return_value=payload)

    assert await service.get_chapter_pages("chapter-1") == payload
    service._cache_set.assert_awaited_once_with(
        "mangadex:at-home:v2:chapter-1", json.dumps(payload), ttl=60
    )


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
