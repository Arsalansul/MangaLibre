from unittest.mock import AsyncMock
from datetime import datetime, timezone

import pytest

from app.services.chapter_providers import (
    ChapterBatch,
    ChapterPages,
    ChapterProviderRegistry,
    MangaDexChapterProvider,
    ProviderCapabilities,
    SourceChapter,
)


class FakeChapterProvider:
    key = "fake"
    capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=True,
        allows_proxying=False,
        supported_languages=frozenset({"ru", "en"}),
    )

    async def get_chapters(self, source_title_id, *, languages, limit=100, offset=0):
        return ChapterBatch(
            items=(SourceChapter("fake-1", "1", next(iter(languages)), pages_count=2),),
            total=1,
        )

    async def get_pages(self, source_chapter_id):
        return ChapterPages(source_chapter_id, ("https://example.test/1.jpg",))

    async def close(self):
        return None


def test_registry_resolves_registered_provider():
    registry = ChapterProviderRegistry()
    provider = FakeChapterProvider()
    registry.register(provider)

    assert registry.get("fake") is provider
    assert registry.keys() == ("fake",)


def test_registry_rejects_unknown_provider_with_available_keys():
    registry = ChapterProviderRegistry()
    registry.register(FakeChapterProvider())

    with pytest.raises(LookupError, match="available providers: fake"):
        registry.get("missing")


@pytest.mark.asyncio
async def test_registry_closes_every_provider():
    registry = ChapterProviderRegistry()
    provider = FakeChapterProvider()
    provider.close = AsyncMock()
    registry.register(provider)

    await registry.close_all()

    provider.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_mangadex_provider_maps_release_and_translator():
    client = AsyncMock()
    client.get_chapters.return_value = {
        "total": 1,
        "data": [{
            "id": "chapter-1",
            "attributes": {
                "chapter": "7.5",
                "volume": "2",
                "title": "Extra",
                "translatedLanguage": "en",
                "pages": 12,
                "hash": "hash-1",
                "publishAt": "2026-09-29T12:34:56Z",
            },
            "relationships": [{
                "type": "scanlation_group",
                "attributes": {"name": "Good Group"},
            }],
        }],
    }
    provider = MangaDexChapterProvider(client)

    batch = await provider.get_chapters("title-1", languages=frozenset({"en"}))

    assert batch.total == 1
    assert batch.items == (SourceChapter(
        source_id="chapter-1",
        chapter_number="7.5",
        language="en",
        title="Extra",
        volume_number="2",
        translator="Good Group",
        pages_count=12,
        content_hash="hash-1",
        published_at=datetime(2026, 9, 29, 12, 34, 56, tzinfo=timezone.utc),
    ),)


@pytest.mark.asyncio
async def test_mangadex_provider_builds_page_urls():
    """Addresses on this site, not on the At-Home node it just asked.

    The node and the content hash expire in about fifteen minutes; a page list
    outlives them. app/api/mangadex.py resolves the pair again per request,
    and tests/test_mangadex_page_proxy.py covers that end of the seam.
    """
    client = AsyncMock()
    client.get_chapter_pages.return_value = {
        "baseUrl": "https://uploads.example",
        "chapter": {"hash": "abc", "data": ["1.jpg", "2.jpg"]},
    }
    provider = MangaDexChapterProvider(client)

    result = await provider.get_pages("chapter-1")

    assert result.pages == (
        "/api/mangadex/images/chapter-1/1.jpg",
        "/api/mangadex/images/chapter-1/2.jpg",
    )
