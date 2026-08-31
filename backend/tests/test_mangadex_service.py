import json
from unittest.mock import AsyncMock

import pytest

from app.services.mangadex_service import MangaDexService


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.raise_for_status = lambda: None

    def json(self):
        return self.payload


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
        "mangadex:at-home:chapter-1", json.dumps(payload), ttl=900
    )


@pytest.mark.asyncio
async def test_fresh_chapter_feed_bypasses_cache_and_replaces_it_with_short_ttl():
    service = MangaDexService()
    service.cache_ttl = 3600
    service._cache_get_json = AsyncMock(return_value={"data": [{"id": "stale"}]})
    service._cache_set = AsyncMock()
    payload = {"data": [{"id": "fresh"}], "total": 1}
    service._request_json = AsyncMock(return_value=payload)

    result = await service.get_chapters("manga-1", fresh=True)

    assert result == payload
    service._cache_get_json.assert_not_awaited()
    service._request_json.assert_awaited_once()
    cache_call = service._cache_set.await_args
    assert cache_call.args[1] == json.dumps(payload)
    assert cache_call.kwargs == {"ttl": 300}
