from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.models import SourceTitleMapping
from app.services.sync_service import SyncService


def _db_holding(existing_title):
    """A session whose only title is `existing_title`, and which has no mappings.

    `sync_manga` asks for the source mapping before it asks for the title, so a
    mock that answers every SELECT with the title would hand the mapping lookup
    a Title and fail on `.title_id`. Answering by entity keeps these tests about
    what they are about.
    """
    # Keep the lightweight object aligned with the model fields used by the
    # shared sync path. Individual tests only spell out values relevant to
    # their assertion; automatic moderation still needs its persisted state.
    defaults = {
        "moderation_override": False,
        "moderation_status": "public",
        "moderation_reason": None,
        "moderation_evidence": [],
    }
    for name, value in defaults.items():
        if not hasattr(existing_title, name):
            setattr(existing_title, name, value)

    def execute(statement, *args, **kwargs):
        entity = statement.column_descriptions[0]["entity"]
        found = None if entity is SourceTitleMapping else existing_title
        return SimpleNamespace(scalar_one_or_none=lambda: found)

    db = AsyncMock()
    db.execute.side_effect = execute
    # Not a coroutine on a real session, and awaiting nothing here is a warning.
    db.add = MagicMock()
    return db


def test_extract_title_prefers_russian_and_maps_language_and_content_rating():
    service = SyncService(AsyncMock())

    extracted = service._extract_title(
        {
            "id": "manga-1",
            "attributes": {
                "title": {"en": "English", "ru": "Русское"},
                "altTitles": [{"ja-ro": "Romaji"}, {"en": "Alternative"}],
                "description": {"en": "English description", "ru": "Описание"},
                "originalLanguage": "ko",
                "contentRating": "erotica",
                "status": "hiatus",
                "year": 2020,
                "availableTranslatedLanguages": ["EN", "ru", "pt_BR", "en", "", None],
                "tags": [
                    {"attributes": {"name": {"en": "Action", "ru": "Экшен"}}},
                    {"attributes": {"name": {"en": "Drama"}}},
                ],
            },
        }
    )

    assert extracted == {
        "mangadex_id": "manga-1",
        "title": "Русское",
        "localized_titles": {"en": "English", "ru": "Русское", "ja-ro": "Romaji"},
        "alt_titles": ["Romaji", "Alternative"],
        "description": "Описание",
        "content_rating": "suggestive",
        "status": "hiatus",
        "type": "manhwa",
        "year": 2020,
        "is_adult": True,
        "available_chapter_languages": ["en", "pt-br", "ru"],
        "chapter_count_hint": None,
        "genre_names": ["Экшен", "Drama"],
    }


def test_extract_title_treats_invalid_available_languages_as_empty():
    service = SyncService(AsyncMock())

    extracted = service._extract_title(
        {
            "id": "manga-invalid-languages",
            "attributes": {
                "title": {"en": "Title"},
                "availableTranslatedLanguages": "ru",
            },
        }
    )

    assert extracted["available_chapter_languages"] == []


def test_extract_title_uses_restricted_tags_even_when_source_says_safe():
    extracted = SyncService(AsyncMock())._extract_title({
        "id": "manga-restricted-tag",
        "attributes": {
            "title": {"en": "Title"},
            "contentRating": "safe",
            "tags": [{"attributes": {"name": {"en": "Incest"}}}],
        },
    })

    assert extracted["content_rating"] == "suggestive"
    assert extracted["is_adult"] is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [("12", 12), ("12.5", 13), (7, 7), (" 3.0 ", 3), (None, None), ("1a", None), (-1, None), (True, None)],
)
def test_parse_chapter_count_hint(value, expected):
    assert SyncService._parse_chapter_count_hint(value) == expected


@pytest.mark.asyncio
async def test_sync_manga_replaces_languages_from_authoritative_payload():
    existing_title = SimpleNamespace(
        id=42,
        title="Old title",
        localized_titles={},
        alt_titles=[],
        available_chapter_languages=["ru", "pt-br"],
        chapter_count_hint=17,
    )
    db = _db_holding(existing_title)
    service = SyncService(db)

    synced = await service.sync_manga(
        {
            "id": "manga-42",
            "attributes": {
                "title": {"en": "Updated title"},
                "availableTranslatedLanguages": ["EN"],
                "lastChapter": None,
            },
        }
    )

    assert synced is existing_title
    assert existing_title.available_chapter_languages == ["en"]
    assert existing_title.chapter_count_hint == 17
    db.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_sync_manga_never_downgrades_an_existing_content_rating():
    existing_title = SimpleNamespace(
        id=42,
        title="Old title",
        localized_titles={},
        alt_titles=[],
        available_chapter_languages=[],
        chapter_count_hint=None,
        content_rating="mature",
        is_adult=False,
    )
    db = _db_holding(existing_title)

    await SyncService(db).sync_manga({
        "id": "manga-42",
        "attributes": {"title": {"en": "Updated title"}, "contentRating": "safe"},
    })

    assert existing_title.content_rating == "mature"


@pytest.mark.asyncio
@pytest.mark.parametrize("attributes", [{"title": {"en": "Updated"}}, {
    "title": {"en": "Updated"}, "availableTranslatedLanguages": None
}])
async def test_sync_manga_preserves_languages_when_aggregate_is_missing(attributes):
    existing_title = SimpleNamespace(
        id=42,
        title="Old title",
        localized_titles={},
        alt_titles=[],
        available_chapter_languages=["ru"],
    )
    db = _db_holding(existing_title)

    await SyncService(db).sync_manga({"id": "manga-42", "attributes": attributes})

    assert existing_title.available_chapter_languages == ["ru"]


@pytest.mark.asyncio
async def test_sync_manga_keeps_a_name_mangadex_does_not_carry():
    """The daily pass must not undo what a team wrote.

    MangaDex answers with the names it has and says nothing about the ones it
    does not, so assigning its object over ours deleted the Russian name a team
    added for a romaji-only title -- the name the site displays and the only one
    a reader searching in Russian can match. Where MangaDex does speak it still
    wins: it is the catalogue.
    """
    existing_title = SimpleNamespace(
        id=42,
        title="Old title",
        localized_titles={"en": "Stale English", "ru": "Название от команды"},
        alt_titles=["Синоним от команды", "Romaji"],
        available_chapter_languages=["ru"],
    )
    db = _db_holding(existing_title)

    await SyncService(db).sync_manga({
        "id": "manga-42",
        "attributes": {
            "title": {"en": "Fresh English"},
            "altTitles": [{"ja-ro": "Romaji"}],
        },
    })

    assert existing_title.localized_titles == {
        "en": "Fresh English",
        "ja-ro": "Romaji",
        "ru": "Название от команды",
    }
    # Kept once, not twice: MangaDex carries "Romaji" as well.
    assert existing_title.alt_titles == ["Romaji", "Синоним от команды"]


def test_extract_cover_and_authors_ignore_incomplete_relationships():
    service = SyncService(AsyncMock())
    manga = {"id": "manga-2"}
    relationships = [
        {"type": "cover_art", "attributes": {}},
        {"type": "cover_art", "attributes": {"fileName": "cover.jpg"}},
        {"type": "author", "attributes": {"name": "Writer"}},
        {"type": "artist", "attributes": {"name": "Artist"}},
        {"type": "author", "attributes": {}},
    ]

    assert service._extract_cover_url(manga, relationships) == (
        "https://uploads.mangadex.org/covers/manga-2/cover.jpg.256.jpg"
    )
    assert service._extract_authors(relationships) == [
        {"name": "Writer", "role": "author"},
        {"name": "Artist", "role": "artist"},
    ]
