"""What MangaDex has just published, in the shape the feed walker reads."""

from unittest.mock import AsyncMock

import pytest

from app.services.chapter_providers.base import ReleaseFeedProvider
from app.services.chapter_providers.mangadex import (
    FEED_PAGE_SIZE,
    MangaDexChapterProvider,
)
from app.services.mangadex_service import MangaDexService


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.raise_for_status = lambda: None

    def json(self):
        return self.payload


def a_chapter(chapter_id, manga_id, name, *, number="1", language="ru"):
    return {
        "id": chapter_id,
        "attributes": {
            "chapter": number,
            "translatedLanguage": language,
            "pages": 20,
        },
        "relationships": [
            {"type": "scanlation_group", "attributes": {"name": "Команда"}},
            {
                "type": "manga",
                "id": manga_id,
                "attributes": {"title": {"ru": name}, "status": "ongoing"},
            },
        ],
    }


@pytest.mark.asyncio
async def test_the_feed_is_never_read_out_of_a_cache():
    service = MangaDexService()
    service._cache_get = AsyncMock(return_value='{"data": [{"id": "stale"}]}')
    service._cache_set = AsyncMock()
    client = AsyncMock()
    client.get.return_value = FakeResponse({"data": []})
    service._get_client = AsyncMock(return_value=client)

    first = await service.get_release_feed()
    second = await service.get_release_feed()

    # The whole point of the pass is to find out what changed. A cached answer
    # would mean a job that wakes every twenty minutes, reads its own previous
    # response and concludes nothing was published -- for as long as the entry
    # lives. Nor is anything written back: one reader, no reuse.
    assert first == second == {"data": []}
    assert client.get.await_count == 2
    service._cache_set.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_feed_asks_for_the_languages_the_site_actually_stores():
    provider = MangaDexChapterProvider(client=AsyncMock())
    provider.client.get_release_feed.return_value = {"data": []}

    await provider.latest_releases()

    languages = provider.client.get_release_feed.await_args.kwargs["translated_language"]
    # Whatever `sync_title_chapters` will go on to store for this source. A
    # narrower feed would leave an English-only release invisible until some
    # other pass happened to touch the title.
    assert set(languages) == set(provider.capabilities.supported_languages)


@pytest.mark.asyncio
async def test_every_release_of_one_work_becomes_one_question_about_that_work():
    provider = MangaDexChapterProvider(client=AsyncMock())
    provider.client.get_release_feed.return_value = {"data": [
        a_chapter("ch-ru", "kaiju", "Кайдзю №8", number="120", language="ru"),
        a_chapter("ch-en", "kaiju", "Кайдзю №8", number="120", language="en"),
        a_chapter("ch-other", "opm", "Ванпанчмен", number="7"),
    ]}

    entries = await provider.latest_releases()

    # The source answers in chapters and the walker asks in works: a title
    # publishing five languages at once is one refresh, not five.
    assert [entry.candidate.source_id for entry in entries] == ["kaiju", "opm"]
    assert [chapter.source_id for chapter in entries[0].chapters] == ["ch-ru", "ch-en"]
    assert entries[0].candidate.title == "Кайдзю №8"
    # Carried, not just counted: the next commit uses these ids to decide
    # whether the work has anything we do not already store.
    assert entries[0].chapters[0].language == "ru"
    assert entries[0].chapters[0].translator == "Команда"


@pytest.mark.asyncio
async def test_a_release_whose_work_was_not_expanded_is_dropped():
    provider = MangaDexChapterProvider(client=AsyncMock())
    provider.client.get_release_feed.return_value = {"data": [
        {"id": "ch-orphan", "attributes": {"chapter": "1"}, "relationships": []},
        a_chapter("ch-ru", "kaiju", "Кайдзю №8"),
    ]}

    entries = await provider.latest_releases()

    # Nothing about it can be attributed, and a candidate filed under an
    # invented id is one no later pass could ever match to anything.
    assert [entry.candidate.source_id for entry in entries] == ["kaiju"]


@pytest.mark.asyncio
async def test_an_older_page_is_an_offset_into_the_same_feed():
    provider = MangaDexChapterProvider(client=AsyncMock())
    provider.client.get_release_feed.return_value = {"data": []}

    await provider.latest_releases(page=3)

    # There is no cursor to persist: the feed always starts at the newest
    # release, so "page" is only how far back this pass is willing to look.
    assert provider.client.get_release_feed.await_args.kwargs["offset"] == 2 * FEED_PAGE_SIZE


def test_the_one_source_the_catalogue_came_from_has_a_feed():
    assert isinstance(MangaDexChapterProvider(client=AsyncMock()), ReleaseFeedProvider)
