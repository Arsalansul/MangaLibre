"""What a new catalogue row inherits from the snapshot that produced it.

Two things are being pinned here. A source whose own identifier is what
`titles.mangadex_id` holds must name the row it creates, and must find the row
that already carries that name instead of adding a second one. And the cover
proxy path belongs to MWX alone, so only an MWX source may be pointed at it.
"""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, MwxCatalogCandidate, SourceTitleMapping, Title
from app.services import mwx_catalog
from app.services.chapter_providers.base import CatalogMetadata
from app.services.mwx_catalog import create_title_from_snapshot, enrich_mwx_metadata

MANGADEX_ID = "2b1c4e70-0000-4000-8000-00000000000a"


class _Describing:
    def __init__(self, snapshot):
        self.snapshot = snapshot

    async def catalog_metadata(self, source_title_id, *, fallback_title=None):
        return CatalogMetadata(source_title_id=source_title_id, snapshot=self.snapshot, raw={})


def _snapshot(title, **extra):
    """The shape `metadata_snapshot` produces, minus whatever a test overrides."""
    snapshot = {
        "title": title, "language": "en", "localized_title": title,
        "alt_titles": [title], "description": None,
        "cover_image": "https://cdn.example.test/cover.png",
        "status": None, "is_adult": False, "genres": [], "authors": [],
        "external_title_id": None, "localized_titles": {"en": title},
        "languages": ["en"], "type": None, "year": None,
        "chapter_count_hint": None, "credits": [],
    }
    snapshot.update(extra)
    return snapshot


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_a_source_that_owns_the_identity_column_names_the_row_it_creates():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title = await create_title_from_snapshot(
                db, _snapshot("Vinland Saga", external_title_id=MANGADEX_ID), "mangadex")
            await db.commit()
        assert title.mangadex_id == MANGADEX_ID
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_source_that_does_not_still_gets_a_local_identity():
    """And an older stored snapshot, from before the schema grew, still works.

    Snapshots are persisted verbatim in `source_title_mappings`, so the keys
    added later are read with `.get` and the ones that predate them are not.
    """
    engine, factory = await _factory()
    old_shape = {
        "title": "Berserk", "language": "en", "localized_title": "Berserk",
        "alt_titles": ["Berserk"], "description": None, "cover_image": None,
        "status": None, "is_adult": False, "genres": [], "authors": [],
    }
    try:
        async with factory() as db:
            title = await create_title_from_snapshot(db, old_shape, "mwx-example")
            await db.commit()
        assert title.mangadex_id.startswith("local:")
        assert title.available_chapter_languages == ["en"]
        assert title.localized_titles == {"en": "Berserk"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_only_an_mwx_source_is_pointed_at_the_mwx_cover_proxy():
    """`/api/mwx/covers/{id}` looks the title up among its `mwx-%` mappings
    alone and 404s otherwise, and nginx holds that 404 for ten minutes -- so a
    non-MWX title sent there would have no cover at all, not a slower one."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            mwx = await create_title_from_snapshot(db, _snapshot("One"), "mwx-example")
            other = await create_title_from_snapshot(
                db, _snapshot("Two", external_title_id=MANGADEX_ID), "mangadex")
            await db.commit()
        assert mwx.cover_image == f"/api/mwx/covers/{mwx.id}"
        assert other.cover_image == "https://cdn.example.test/cover.png"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_fields_the_snapshot_gained_reach_the_new_row():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title = await create_title_from_snapshot(db, _snapshot(
                "Oyasumi Punpun", type="manga", year=2007, chapter_count_hint=147,
                languages=["en", "ru"], localized_titles={"en": "Goodnight Punpun"},
            ), "mwx-example")
            await db.commit()
        assert (title.type, title.year, title.chapter_count_hint) == ("manga", 2007, 147)
        assert title.available_chapter_languages == ["en", "ru"]
        assert title.localized_titles == {"en": "Goodnight Punpun"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_candidate_naming_a_title_we_already_have_is_mapped_not_duplicated(monkeypatch):
    """The common case, not an edge one: `sync_manga` writes the identifier into
    the column and no mapping row at all, so a MangaDex candidate for a title
    already in the catalogue is found by neither the mapping nor -- when the
    source renamed it -- by its name. Only the identifier answers.
    """
    engine, factory = await _factory()
    monkeypatch.setattr(
        mwx_catalog.chapter_provider_registry, "get",
        lambda key: _Describing(_snapshot("Goodnight Punpun", external_title_id=MANGADEX_ID)),
    )
    try:
        async with factory() as db:
            existing = Title(mangadex_id=MANGADEX_ID, title="Oyasumi Punpun",
                             alt_titles=["Oyasumi Punpun"])
            db.add(existing)
            await db.flush()
            db.add(MwxCatalogCandidate(
                source_key="mangadex", source_title_id=MANGADEX_ID,
                catalog_title="Goodnight Punpun", state="pending",
            ))
            await db.commit()
            existing_id = existing.id

            report = await enrich_mwx_metadata(db)

            titles = (await db.execute(select(Title))).scalars().all()
            mapping = (await db.execute(select(SourceTitleMapping))).scalar_one()
        assert report["created"] == 0 and report["failed"] == 0
        assert [title.id for title in titles] == [existing_id]
        assert (mapping.title_id, mapping.source_key) == (existing_id, "mangadex")
    finally:
        await engine.dispose()
