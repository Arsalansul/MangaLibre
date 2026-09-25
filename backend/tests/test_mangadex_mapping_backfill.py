"""The one-off that gives MangaDex titles the mapping row they never got."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import init_db
from app.models.models import Base, SourceTitleMapping, Title


async def a_database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


async def a_title(db, mangadex_id, name):
    title = Title(mangadex_id=mangadex_id, title=name)
    db.add(title)
    await db.flush()
    return title


@pytest.mark.asyncio
async def test_a_title_imported_from_mangadex_gains_the_mapping_it_never_had():
    sessions = await a_database()
    async with sessions() as db:
        imported = await a_title(db, "b0c1-uuid", "Kaiju No. 8")
        await db.commit()

        await db.execute(text(init_db.BACKFILL_MANGADEX_MAPPINGS))
        await db.commit()

        mapping = await db.scalar(select(SourceTitleMapping))

    assert mapping.title_id == imported.id
    assert mapping.source_key == "mangadex"
    assert mapping.source_title_id == "b0c1-uuid"
    # Not a guess: the title carries the source's own identifier, which is how
    # it came to exist at all.
    assert mapping.confirmed is True
    # Deliberately no snapshot. `apply_snapshot` reads a missing one as "no
    # opinion was ever recorded" and only fills fields that are still empty;
    # writing today's MangaDex description in would make the next refresh
    # believe it had authored every field it finds, editorial edits included.
    assert mapping.metadata_snapshot is None


@pytest.mark.asyncio
async def test_a_title_that_was_never_on_mangadex_is_left_alone():
    sessions = await a_database()
    async with sessions() as db:
        await a_title(db, "local:team-upload", "Перевод команды")
        await db.commit()

        await db.execute(text(init_db.BACKFILL_MANGADEX_MAPPINGS))
        await db.commit()

        rows = (await db.execute(select(SourceTitleMapping))).scalars().all()

    # `local:` ids are this site's own, minted for titles MangaDex does not
    # have. A mapping would send the next refresh to ask MangaDex about an id
    # it has never heard of.
    assert rows == []


@pytest.mark.asyncio
async def test_a_title_already_mapped_by_hand_keeps_the_mapping_it_has():
    sessions = await a_database()
    async with sessions() as db:
        title = await a_title(db, "b0c1-uuid", "Kaiju No. 8")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="mangadex",
            source_title_id="corrected-by-hand", confirmed=True,
        ))
        await db.commit()

        await db.execute(text(init_db.BACKFILL_MANGADEX_MAPPINGS))
        await db.commit()

        rows = (await db.execute(select(SourceTitleMapping))).scalars().all()

    # `titles.mangadex_id` and an existing mapping can disagree -- somebody
    # repointed the mapping. The one a human chose wins, and there is only ever
    # one row per (title, source) anyway.
    assert len(rows) == 1
    assert rows[0].source_title_id == "corrected-by-hand"


@pytest.mark.asyncio
async def test_running_it_again_changes_nothing():
    sessions = await a_database()
    async with sessions() as db:
        await a_title(db, "b0c1-uuid", "Kaiju No. 8")
        await a_title(db, "local:team-upload", "Перевод команды")
        await db.commit()

        await db.execute(text(init_db.BACKFILL_MANGADEX_MAPPINGS))
        await db.commit()
        first = (await db.execute(select(SourceTitleMapping))).scalars().all()
        await db.execute(text(init_db.BACKFILL_MANGADEX_MAPPINGS))
        await db.commit()
        second = (await db.execute(select(SourceTitleMapping))).scalars().all()

    # `init_db` runs on every backend start, so this statement meets an already
    # converted database far more often than it meets a fresh one.
    assert [row.id for row in second] == [row.id for row in first]
    assert len(second) == 1
