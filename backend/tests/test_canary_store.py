"""The canaries' memory, on its own.

What a canary concludes is tested where the canaries are. This file asks only
whether the reading survives -- across a second write, across a second signal,
and across the restart that is the whole reason it is not held in memory.
"""
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, CanarySnapshot
from app.services import canary_store


async def a_database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_a_signal_nobody_has_written_is_not_an_error():
    """The first pass after a deploy finds an empty table, and that is normal.

    A canary with no previous reading has nothing to compare against and has
    to stay quiet; treating the absence as a change would make every deploy
    end in an alert.
    """
    sessions = await a_database()
    async with sessions() as db:
        assert await canary_store.read(db, "feed.sources_dropped") is None


@pytest.mark.asyncio
async def test_a_reading_written_once_is_read_back_as_written():
    sessions = await a_database()
    async with sessions() as db:
        await canary_store.write(
            db, "feed.sources_dropped", observed={"count": 12}, streak=1
        )
        await db.commit()

    async with sessions() as db:
        snapshot = await canary_store.read(db, "feed.sources_dropped")
        assert snapshot.observed == {"count": 12}
        assert snapshot.streak == 1
        assert snapshot.observed_at is not None


@pytest.mark.asyncio
async def test_writing_the_same_signal_again_replaces_it_rather_than_piling_up():
    """One row per signal. The question is what is true now."""
    sessions = await a_database()
    async with sessions() as db:
        await canary_store.write(db, "feed.sources_dropped", observed={"count": 12}, streak=1)
        await db.commit()
    async with sessions() as db:
        await canary_store.write(db, "feed.sources_dropped", observed={"count": 400}, streak=2)
        await db.commit()

    async with sessions() as db:
        rows = (await db.execute(
            CanarySnapshot.__table__.select()
        )).all()
        assert len(rows) == 1
        snapshot = await canary_store.read(db, "feed.sources_dropped")
        assert snapshot.observed == {"count": 400}
        assert snapshot.streak == 2


@pytest.mark.asyncio
async def test_two_signals_do_not_overwrite_each_other():
    """They are written by different passes and read by different canaries."""
    sessions = await a_database()
    async with sessions() as db:
        await canary_store.write(db, "feed.sources_dropped", observed={"count": 12}, streak=1)
        await canary_store.write(db, "sweep.retired", observed={"count": 3}, streak=0)
        await db.commit()

    async with sessions() as db:
        assert (await canary_store.read(db, "feed.sources_dropped")).observed == {"count": 12}
        assert (await canary_store.read(db, "sweep.retired")).observed == {"count": 3}


@pytest.mark.asyncio
async def test_a_streak_survives_the_process_that_started_it():
    """This is the entire reason the reading is not held in memory.

    A pass finding nothing once is ordinary; finding nothing twice running is
    a fault. A restart between the two is not a reason to start counting
    again -- a restart is one of the things that goes wrong.
    """
    sessions = await a_database()
    async with sessions() as db:
        await canary_store.write(db, "feed.sources_dropped", observed={"count": 0}, streak=1)
        await db.commit()

    # A new session against the same database is as much of a restart as this
    # test can stage; nothing in `canary_store` holds state between calls.
    async with sessions() as db:
        previous = await canary_store.read(db, "feed.sources_dropped")
        await canary_store.write(
            db, "feed.sources_dropped", observed={"count": 0}, streak=previous.streak + 1
        )
        await db.commit()

    async with sessions() as db:
        assert (await canary_store.read(db, "feed.sources_dropped")).streak == 2


@pytest.mark.asyncio
async def test_an_unchanged_reading_still_records_that_it_was_looked_at():
    """Otherwise a canary that keeps saying the same thing looks like one that stopped."""
    sessions = await a_database()
    async with sessions() as db:
        await canary_store.write(db, "sweep.retired", observed={"count": 3}, streak=0)
        await db.commit()
        first = (await canary_store.read(db, "sweep.retired")).observed_at

    async with sessions() as db:
        await canary_store.write(db, "sweep.retired", observed={"count": 3}, streak=0)
        await db.commit()
        again = (await canary_store.read(db, "sweep.retired")).observed_at

    assert again >= first


@pytest.mark.asyncio
async def test_nothing_is_written_until_the_caller_commits():
    """The canary shares the pass's transaction; a pass that rolls back wrote nothing."""
    sessions = await a_database()
    async with sessions() as db:
        await canary_store.write(db, "sweep.retired", observed={"count": 3}, streak=0)
        await db.rollback()

    async with sessions() as db:
        assert await canary_store.read(db, "sweep.retired") is None
