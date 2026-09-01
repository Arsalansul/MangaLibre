from unittest.mock import AsyncMock

from app.services.sync_service import SyncService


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
        "status": "hiatus",
        "type": "manhwa",
        "year": 2020,
        "is_adult": True,
        "genre_names": ["Экшен", "Drama"],
    }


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
