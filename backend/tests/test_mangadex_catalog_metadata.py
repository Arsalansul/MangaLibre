"""MangaDex answering the same question every other source answers.

The point of routing it through the candidate queue at all is that there is
one gateway and one set of rules, so what matters here is that the snapshot it
produces is the shared shape -- and that it is built from the extractors
`sync_manga` already uses, rather than from a second reading of the payload
that could drift away from them.
"""
import pytest

from app.services.chapter_providers.base import CatalogMetadataProvider
from app.services.chapter_providers.mangadex import MangaDexChapterProvider
from app.services.sync_service import catalog_snapshot

MANGADEX_ID = "801513ba-a712-498c-8f57-cae55b38cc92"

MANGA = {
    "id": MANGADEX_ID,
    "type": "manga",
    "attributes": {
        "title": {"en": "Berserk"},
        "altTitles": [{"ru": "Берсерк"}, {"ja": "ベルセルク"}],
        "description": {"en": "Guts.", "ru": "Гатс."},
        "status": "hiatus",
        "year": 1989,
        "contentRating": "suggestive",
        "originalLanguage": "ja",
        "lastChapter": "364",
        "availableTranslatedLanguages": ["en", "RU"],
        "tags": [{"attributes": {"name": {"en": "Action"}}}],
    },
    "relationships": [
        {"type": "author", "attributes": {"name": "Miura Kentarou"}},
        {"type": "artist", "attributes": {"name": "Studio Gaga"}},
        {"type": "cover_art", "attributes": {"fileName": "cover.jpg"}},
    ],
}


class _Client:
    def __init__(self, payload):
        self.payload = payload
        self.asked = []

    async def get_manga_detail(self, manga_id, *, include_cover_gallery=False):
        self.asked.append(manga_id)
        assert include_cover_gallery is True
        return self.payload


def test_the_snapshot_is_the_shape_every_other_source_produces():
    snapshot = catalog_snapshot(MANGA)
    assert snapshot["title"] == "Berserk"
    assert snapshot["external_title_id"] == MANGADEX_ID
    # `altTitles` is where MangaDex keeps the Russian name, and `_extract_title`
    # folds it into the localized map -- which is why `language` is ru here
    # while the primary name stays the English one it chose.
    assert snapshot["localized_titles"]["ru"] == "Берсерк"
    assert snapshot["language"] == "ru"
    assert snapshot["status"] == "hiatus"
    assert (snapshot["type"], snapshot["year"]) == ("manga", 1989)
    assert snapshot["chapter_count_hint"] == 364
    assert snapshot["languages"] == ["en", "ru"]
    assert snapshot["genres"] == ["Action"]
    assert snapshot["content_rating"] == "mature"
    assert snapshot["is_adult"] is False


def test_the_matcher_gets_plain_names_and_the_roles_ride_alongside():
    """`author_keys` reads strings; retyping `authors` would cost it the signal
    silently, which is why the roles are a separate key."""
    snapshot = catalog_snapshot(MANGA)
    assert snapshot["authors"] == ["Miura Kentarou", "Studio Gaga"]
    assert snapshot["credits"] == [
        {"name": "Miura Kentarou", "role": "author"},
        {"name": "Studio Gaga", "role": "artist"},
    ]


def test_a_work_with_no_names_at_all_still_names_a_language():
    """`create_title_from_snapshot` and `apply_snapshot` both read `language`
    with a bare subscript, so a payload that names nothing must not leave the
    key out or produce None."""
    snapshot = catalog_snapshot({"id": MANGADEX_ID, "attributes": {}, "relationships": []})
    assert snapshot["language"] == "en"
    assert snapshot["languages"] == ["en"]
    assert snapshot["cover_image"] is None


@pytest.mark.asyncio
async def test_the_provider_answers_through_the_capability():
    provider = MangaDexChapterProvider(client=_Client({"data": MANGA}))
    assert isinstance(provider, CatalogMetadataProvider)

    found = await provider.catalog_metadata(MANGADEX_ID)

    # The identity the mapping is keyed by is the bare uuid `get_chapters`
    # takes, which is what makes a MangaDex candidate usable as it stands.
    assert found.source_title_id == MANGADEX_ID
    assert found.snapshot["title"] == "Berserk"
    # Relations are read from the untouched payload: they are a MangaDex-only
    # notion and no snapshot key carries them.
    assert found.raw["relationships"][0]["type"] == "author"


@pytest.mark.asyncio
async def test_a_work_mangadex_does_not_have_is_not_a_half_built_snapshot():
    provider = MangaDexChapterProvider(client=_Client({"data": None}))
    with pytest.raises(LookupError):
        await provider.catalog_metadata(MANGADEX_ID)
