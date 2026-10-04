import httpx
import pytest
from datetime import datetime, timezone

from app.services.chapter_providers.mangapdf import MangaPdfChapterProvider


def _provider(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return MangaPdfChapterProvider("https://source.test", client=client), client


@pytest.mark.asyncio
async def test_mangapdf_search_and_chapter_mapping():
    def handler(request):
        assert request.headers["X-Client"] == "api-consumer"
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"items": [
                {"id": "solo", "title": "Solo Leveling", "thumbnail_url": "https://img/cover.jpg"}
            ]})
        return httpx.Response(200, json={"chapters": [
            {"id": "c2", "name": "Chapter 2", "number": 2, "scanlator": "Group"},
            {"id": "c1", "name": "Chapter 1", "number": 1, "scanlator": None,
             "uploaded_at": "2025-04-03T10:20:30Z"},
        ]})

    provider, client = _provider(handler)
    candidates = await provider.search_titles("Solo Leveling")
    batch = await provider.get_chapters("solo", languages=frozenset({"en"}), limit=1, offset=1)

    assert candidates[0].source_id == "solo"
    assert candidates[0].cover_url == "https://img/cover.jpg"
    assert batch.total == 2
    assert batch.items[0].source_id == "c1"
    assert batch.items[0].language == "en"
    assert batch.items[0].published_at == datetime(2025, 4, 3, 10, 20, 30, tzinfo=timezone.utc)
    await client.aclose()


@pytest.mark.asyncio
async def test_mangapdf_pages_are_ordered_and_other_languages_are_empty():
    def handler(request):
        return httpx.Response(200, json={"pages": [
            {"index": 2, "image_url": "https://img/2.jpg"},
            {"index": 1, "image_url": "https://img/1.jpg"},
        ]})

    provider, client = _provider(handler)
    empty = await provider.get_chapters("solo", languages=frozenset({"ru"}))
    pages = await provider.get_pages("chapter")

    assert empty.total == 0
    assert pages.pages == ("https://img/1.jpg", "https://img/2.jpg")
    await client.aclose()
