"""Which mappings a sweep draws, and which it refuses to draw.

The selection alone, with no source contacted: this is the half of the sweep
that decides, and it is the half that can starve a work for months without
anything looking wrong.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, SourceTitleMapping, Title
from app.services import source_sweep
from app.services.source_sweep import (
    due_mappings, record_failure, sweepable_source_keys,
)

NOW = datetime(2026, 9, 24, 12, 0, tzinfo=timezone.utc)
MIN_AGE = timedelta(hours=24)
RETRY_AFTER = timedelta(days=7)


class _Provider:
    def __init__(self, key):
        self.key = key


class _Registry:
    def __init__(self, *keys):
        self.providers = {key: _Provider(key) for key in keys}

    def keys(self):
        return tuple(self.providers)

    def get(self, key):
        return self.providers.get(key)


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _map(db, source_key, **columns):
    """One mapping on a title of its own, in the order they are added."""
    title = Title(mangadex_id=f"local:{source_key}:{columns.get('tag', id(columns))}",
                  title="Work")
    db.add(title)
    await db.flush()
    columns.pop("tag", None)
    mapping = SourceTitleMapping(
        title_id=title.id, source_key=source_key,
        source_title_id=f"{source_key}/{title.id}", **columns,
    )
    db.add(mapping)
    await db.flush()
    return mapping


async def _due(db, source_key, limit=10):
    return await due_mappings(db, source_key, limit=limit, min_age=MIN_AGE,
                              retry_after=RETRY_AFTER, now=NOW)


@pytest.mark.asyncio
async def test_a_source_is_asked_first_about_what_it_has_never_been_asked_about():
    """Import order among the unasked, because that is the only order there is.

    On the development catalogue this is nearly every row: 262 thousand
    mappings of which about three hundred carry a stamp at all. So the first
    cycle is this branch and almost nothing else.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            old = await _map(db, "mwx-a", tag=1,
                             chapters_refreshed_at=NOW - timedelta(days=30))
            first = await _map(db, "mwx-a", tag=2)
            second = await _map(db, "mwx-a", tag=3)
            await db.commit()

            drawn = await _due(db, "mwx-a")

        assert [row[0] for row in drawn] == [first.id, second.id, old.id]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_after_that_the_one_asked_about_longest_ago_goes_first():
    """Strict FIFO on the answer, which is what makes the queue a round.

    A dormant completed work is exactly what a sweep is for, and it is exactly
    what an ordering by "when did this last change" starves: it never changes,
    so it stands at the head forever and a budgeted pass spends every tick on
    it. Ordering by when it was last *asked* cannot do that -- everything
    reaches the head once per cycle, whatever it contains.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            recent = await _map(db, "mwx-a", tag=1,
                                chapters_refreshed_at=NOW - timedelta(days=2))
            ancient = await _map(db, "mwx-a", tag=2,
                                 chapters_refreshed_at=NOW - timedelta(days=400))
            middle = await _map(db, "mwx-a", tag=3,
                                chapters_refreshed_at=NOW - timedelta(days=9))
            await db.commit()

            drawn = await _due(db, "mwx-a")

        assert [row[0] for row in drawn] == [ancient.id, middle.id, recent.id]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_mapping_asked_about_today_is_not_asked_about_again():
    """How the feed tells the sweep what it did, without telling it.

    Both wind `chapters_refreshed_at`, so a work the feed has just refreshed
    falls outside the window by itself. Without this the two jobs would ask
    the same site about the same work within minutes of each other.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            await _map(db, "nyora-a", tag=1,
                       chapters_refreshed_at=NOW - timedelta(hours=1))
            due = await _map(db, "nyora-a", tag=2,
                             chapters_refreshed_at=NOW - timedelta(hours=25))
            await db.commit()

            assert [row[0] for row in await _due(db, "nyora-a")] == [due.id]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_budget_is_filled_from_the_unasked_before_the_stale():
    """And the second stage asks only for what the first left room for."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            unasked = [await _map(db, "mwx-a", tag=n) for n in range(3)]
            await _map(db, "mwx-a", tag=9,
                       chapters_refreshed_at=NOW - timedelta(days=400))
            await db.commit()

            drawn = await _due(db, "mwx-a", limit=2)

        assert [row[0] for row in drawn] == [unasked[0].id, unasked[1].id]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_mapping_a_person_stopped_stays_stopped():
    """`chapter_refresh_error` is a verdict, and only a person lifts it.

    The same condition `catalog.py` and `source_feeds` apply. A sweep that
    ignored it would re-enter an adapter that is known not to work, on every
    cycle, on every title of the source whose markup changed.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            await _map(db, "mwx-a", tag=1, chapter_refresh_error="no chapters found")
            fine = await _map(db, "mwx-a", tag=2)
            await db.commit()

            assert [row[0] for row in await _due(db, "mwx-a")] == [fine.id]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_mapping_that_just_failed_is_left_to_cool_off():
    """A deleted page answers 404 forever, and the sweep may not conclude that.

    So it is asked again -- but once a week, not once a cycle, which is the
    price of refusing to let a sweep declare a mapping dead.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            hot = await _map(db, "mwx-a", tag=1,
                             chapter_refresh_failed_at=NOW - timedelta(days=1))
            cold = await _map(db, "mwx-a", tag=2,
                              chapter_refresh_failed_at=NOW - timedelta(days=8))
            await db.commit()

            assert [row[0] for row in await _due(db, "mwx-a")] == [cold.id]

            # And a failure notes only the time: no error, so nothing is
            # stopped and no bug report goes out.
            await record_failure(db, hot.id, now=NOW)
            noted = await db.get(SourceTitleMapping, hot.id)
            await db.refresh(noted)
            assert noted.chapter_refresh_error is None
            assert noted.chapter_refresh_failed_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_only_the_sources_we_have_mappings_for_and_can_still_reach(monkeypatch):
    """Three ways a source is not sweepable, and none of them is a guard.

    `local` reads our own database and would write our rows back unchanged;
    an excluded legacy key duplicates traffic MWX already makes; and a key
    this build no longer registers has nothing that could answer for it.
    Drawn from the mappings rather than the registry, so a registered source
    nobody is mapped to costs no query at all.
    """
    engine, factory = await _factory()
    monkeypatch.setattr(source_sweep, "chapter_provider_registry",
                        _Registry("mwx-a", "nyora-a", "mangadex", "local", "retired"))
    monkeypatch.setattr(
        source_sweep.get_settings(), "EXTRA_PROVIDER_SYNC_EXCLUDED_KEYS", ("retired",),
        raising=False,
    )
    try:
        async with factory() as db:
            for key in ("mwx-a", "nyora-a", "mangadex", "local", "retired", "dropped"):
                await _map(db, key, tag=key)
            await db.commit()

            assert await sweepable_source_keys(db) == ["mangadex", "mwx-a", "nyora-a"]
    finally:
        await engine.dispose()
