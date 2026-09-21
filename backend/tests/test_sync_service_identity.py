"""Which row `sync_manga` decides a MangaDex work already is.

The decision needs real rows: it turns on a mapping and a column disagreeing,
and a mock session that answers every SELECT the same way cannot express that.
"""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, SourceTitleMapping, Title
from app.services.sync_service import SyncService

MANGADEX_ID = "8f3e1b52-0000-4000-8000-000000000001"


def _payload(title: str) -> dict:
    return {
        "id": MANGADEX_ID,
        "attributes": {"title": {"en": title}, "availableTranslatedLanguages": ["en"]},
        "relationships": [],
    }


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
async def test_a_local_title_mapped_to_mangadex_is_updated_rather_than_duplicated():
    """A title created here and later matched to MangaDex keeps its own id.

    `api/teams.py` reads that "local:" prefix as the team's right to edit the
    title, so the match must not rewrite it -- which leaves the mapping as the
    only thing naming the work. Looking the title up by the column alone found
    nothing, inserted a second Title, and the insert of its mapping then hit
    uq_source_title_identity and took the whole catalogue batch down with it.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            local = Title(mangadex_id="local:abc", title="Наш тайтл", alt_titles=[])
            db.add(local)
            await db.flush()
            db.add(SourceTitleMapping(
                title_id=local.id, source_key="mangadex", source_title_id=MANGADEX_ID,
            ))
            await db.commit()
            local_id = local.id

            title = await SyncService(db).sync_manga(_payload("Upstream name"))
            await db.commit()

            assert title.id == local_id
            assert title.mangadex_id == "local:abc"
            assert title.title == "Upstream name"
            assert len((await db.execute(select(Title))).scalars().all()) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_title_with_no_mapping_is_still_found_by_its_column():
    """The seed path writes the column first, so it stays the fallback."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            db.add(Title(mangadex_id=MANGADEX_ID, title="Seeded", alt_titles=[]))
            await db.commit()

            title = await SyncService(db).sync_manga(_payload("Upstream name"))
            await db.commit()

            assert title.title == "Upstream name"
            assert len((await db.execute(select(Title))).scalars().all()) == 1
            mapping = (await db.execute(select(SourceTitleMapping))).scalar_one()
            assert (mapping.title_id, mapping.source_title_id) == (title.id, MANGADEX_ID)
    finally:
        await engine.dispose()
