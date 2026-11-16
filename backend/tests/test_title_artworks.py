from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import CheckConstraint, UniqueConstraint

from app.models.models import Title, TitleArtwork
from app.schemas.schemas import TitleDetailResponse, TitleResponse
from app.services.mwx_metadata import upsert_snapshot_artwork
from app.services.sync_service import SyncService


def test_artwork_model_has_stable_identity_cascade_and_poster_constraint():
    table = TitleArtwork.__table__
    unique = next(c for c in table.constraints if isinstance(c, UniqueConstraint))
    check = next(c for c in table.constraints if isinstance(c, CheckConstraint))

    assert [column.name for column in unique.columns] == [
        "title_id", "source_key", "source_image_id",
    ]
    assert next(iter(table.c.title_id.foreign_keys)).ondelete == "CASCADE"
    assert "poster" in str(check.sqltext)
    assert Title.artworks.property.cascade.delete_orphan


def test_mangadex_artworks_are_deduplicated_by_stable_relationship_identity():
    artworks = SyncService._extract_artworks(
        {"id": "work-1"},
        [
            {"id": "cover-a", "type": "cover_art", "attributes": {"fileName": "old.jpg"}},
            {"id": "cover-a", "type": "cover_art", "attributes": {"fileName": "duplicate.jpg"}},
            {"id": "cover-b", "type": "cover_art", "attributes": {"fileName": "second.jpg"}},
            {"id": "screen", "type": "image", "attributes": {"fileName": "wide.jpg"}},
        ],
    )

    assert [(item["source_image_id"], item["sort_order"]) for item in artworks] == [
        ("cover-a", 10), ("cover-b", 30),
    ]
    assert all(item["kind"] == "poster" for item in artworks)


@pytest.mark.asyncio
async def test_upsert_updates_stale_url_and_inserts_new_role_without_duplicates():
    existing = SimpleNamespace(
        source_image_id="cover-a", image_url="old", kind="poster", sort_order=99,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.scalars.return_value = SimpleNamespace(all=lambda: [existing])

    await SyncService(db)._upsert_artworks(7, "mangadex", [
        {"source_image_id": "cover-a", "image_url": "fresh", "kind": "poster", "sort_order": 10},
        {"source_image_id": "cover-b", "image_url": "second", "kind": "poster", "sort_order": 20},
    ])

    assert (existing.image_url, existing.sort_order) == ("fresh", 10)
    inserted = db.add.call_args.args[0]
    assert (inserted.title_id, inserted.source_key, inserted.source_image_id) == (7, "mangadex", "cover-b")
    assert inserted.image_url == "second"


@pytest.mark.asyncio
async def test_empty_artwork_snapshot_preserves_last_valid_rows():
    db = AsyncMock()
    await SyncService(db)._upsert_artworks(7, "mangadex", [])
    db.scalars.assert_not_awaited()


@pytest.mark.asyncio
async def test_mwx_snapshot_upserts_one_stable_primary_artwork_per_source():
    existing = SimpleNamespace(
        image_url="old", kind="poster", sort_order=999,
    )
    db = AsyncMock()
    db.add = MagicMock()
    db.scalar.side_effect = [None, existing]

    await upsert_snapshot_artwork(
        db, 7, "mwx-remanga", {"cover_image": "https://old.example/cover.jpg"},
    )
    inserted = db.add.call_args.args[0]
    assert (inserted.title_id, inserted.source_key, inserted.source_image_id) == (
        7, "mwx-remanga", "primary",
    )
    assert inserted.image_url == "/api/mwx/covers/7?source=mwx-remanga"

    await upsert_snapshot_artwork(
        db, 7, "mwx-remanga", {"cover_image": "https://new.example/cover.jpg"},
    )
    assert db.add.call_count == 1
    assert existing.image_url == "/api/mwx/covers/7?source=mwx-remanga"
    assert (existing.kind, existing.sort_order) == ("poster", 100)


@pytest.mark.asyncio
async def test_mwx_empty_snapshot_preserves_last_valid_artwork():
    db = AsyncMock()

    await upsert_snapshot_artwork(db, 7, "mwx-remanga", {"cover_image": None})

    db.scalar.assert_not_awaited()


def test_only_detail_schema_exposes_public_artwork_urls(monkeypatch):
    title = SimpleNamespace(
        id=1, mangadex_id="work-1", title="Work", localized_titles={}, alt_titles=[],
        available_chapter_languages=[], chapter_count_hint=None, chapter_counts_by_language={},
        description=None, cover_image=None, status=None, type="manga", rating=0,
        rating_count=0, rating_seed_source=None, rating_seed_source_url=None, year=None,
        content_rating="safe", genres=[], authors=[], artworks=[SimpleNamespace(
            id=3, source_key="mangadex", source_image_id="cover-a",
            image_url="https://uploads.mangadex.org/covers/work-1/a.jpg.256.jpg",
            kind="poster", sort_order=10,
        )],
    )
    monkeypatch.setattr("app.schemas.schemas.public_cover_url", lambda url: f"public:{url}" if url else url)

    compact = TitleResponse.model_validate(title).model_dump()
    detail = TitleDetailResponse.model_validate(title)

    assert "artworks" not in compact
    assert detail.artworks[0].image_url.startswith("public:https://")
