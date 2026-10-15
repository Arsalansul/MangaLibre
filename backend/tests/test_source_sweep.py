"""Which mappings a sweep draws, and which it refuses to draw.

The selection alone, with no source contacted: this is the half of the sweep
that decides, and it is the half that can starve a work for months without
anything looking wrong.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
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
        # Raises, like the real `ChapterProviderRegistry.get`. It used to be
        # `dict.get`, which answers None for an unknown key -- so the double
        # asserted the opposite of the contract, and
        # `sweepable_source_keys` passed its test while raising LookupError
        # against every real catalogue that holds a retired source.
        try:
            return self.providers[key]
        except KeyError as exc:
            raise LookupError(f"Unknown chapter provider {key!r}") from exc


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
    content_rating = columns.pop("content_rating", "safe")
    title = Title(mangadex_id=f"local:{source_key}:{columns.get('tag', id(columns))}",
                  title="Work", content_rating=content_rating)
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
        source_sweep.get_settings(), "BACKGROUND_SYNC_EXCLUDED_KEYS", ("retired",),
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


class _FakeSync:
    """The one writer, replaced: a sweep must be testable without a network."""

    asked: list[tuple[int, str]] = []
    fails_for: set[str] = set()
    # source_key -> what the n-th request to it raises, None for a success.
    # The last entry stands for every request after it, so a site that is
    # simply down is one item and "one bad row, then fine" is two.
    script: dict[str, list] = {}

    def __init__(self, db):
        self.db = db

    async def sync_title_chapters(self, title_id, source_key=None):
        _FakeSync.asked.append((title_id, source_key))
        if source_key in _FakeSync.fails_for:
            raise RuntimeError(f"{source_key} is down")
        plan = _FakeSync.script.get(source_key)
        if plan:
            nth = sum(1 for _, key in _FakeSync.asked if key == source_key) - 1
            failure = plan[min(nth, len(plan) - 1)]
            if failure is not None:
                raise failure
        return 1


def _status(code):
    """What a source answering `code` looks like by the time a sweep sees it."""
    request = httpx.Request("GET", "https://example.test/x")
    return httpx.HTTPStatusError(
        str(code), request=request, response=httpx.Response(code, request=request)
    )


async def _stamped(db, source_key):
    return (await db.scalars(select(SourceTitleMapping).where(
        SourceTitleMapping.source_key == source_key,
        SourceTitleMapping.chapter_refresh_failed_at.is_not(None),
    ))).all()


def _install(monkeypatch, *, fails_for=(), script=None):
    _FakeSync.asked = []
    _FakeSync.fails_for = set(fails_for)
    _FakeSync.script = dict(script or {})
    import app.services.sync_service as sync_service
    monkeypatch.setattr(sync_service, "SyncService", _FakeSync)
    return _FakeSync


async def _sweep(db, *, budget_per_source=2, budget_overrides=None, source_keys=None):
    return await source_sweep.sweep_sources(
        db, budget_per_source=budget_per_source, budget_overrides=budget_overrides,
        min_age=MIN_AGE, retry_after=RETRY_AFTER, source_keys=source_keys, now=NOW,
    )


@pytest.mark.asyncio
async def test_each_source_is_asked_about_its_own_budget_and_no_more(monkeypatch):
    """Per source, not per pass. An unbudgeted pass is the thing being replaced.

    And a larger source does not get a larger share by being larger: the tick
    is the same size for a site with 57 thousand mappings and one with 18.
    Overrides exist to say otherwise deliberately, in one place.
    """
    engine, factory = await _factory()
    fake = _install(monkeypatch)
    try:
        async with factory() as db:
            for n in range(5):
                await _map(db, "mwx-a", tag=n)
            for n in range(5):
                await _map(db, "mwx-b", tag=n)
            await db.commit()

            report = await _sweep(db, source_keys=["mwx-a", "mwx-b"],
                                  budget_overrides={"mwx-b": 3})

        assert report["refreshed"] == 5
        assert sum(1 for _, key in fake.asked if key == "mwx-a") == 2
        assert sum(1 for _, key in fake.asked if key == "mwx-b") == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_sources_are_taken_in_turn_rather_than_one_at_a_time(monkeypatch):
    """Two requests to one site always have every other site between them.

    Cheaper politeness than a sleep, because the waiting time is spent on
    somebody else's work -- and it is what stops a slow site from owning the
    whole tick before the next one is reached at all.
    """
    engine, factory = await _factory()
    fake = _install(monkeypatch)
    try:
        async with factory() as db:
            for key in ("mwx-a", "mwx-b", "mwx-c"):
                for n in range(2):
                    await _map(db, key, tag=n)
            await db.commit()

            await _sweep(db, source_keys=["mwx-a", "mwx-b", "mwx-c"])

        assert [key for _, key in fake.asked] == [
            "mwx-a", "mwx-b", "mwx-c", "mwx-a", "mwx-b", "mwx-c",
        ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_source_that_is_down_is_dropped_and_the_others_carry_on(monkeypatch):
    """One site being down must cost that site's tick and nobody else's.

    Three in a row is the same threshold `source_feeds` uses. The sources are
    interleaved, so the healthy one is being served throughout -- the test
    would pass by accident if the dead one were drained first.
    """
    engine, factory = await _factory()
    fake = _install(monkeypatch, fails_for=["mwx-dead"])
    try:
        async with factory() as db:
            for n in range(6):
                await _map(db, "mwx-dead", tag=n)
            for n in range(6):
                await _map(db, "mwx-live", tag=n)
            await db.commit()

            report = await _sweep(db, source_keys=["mwx-dead", "mwx-live"],
                                  budget_per_source=6)

            assert report == {"refreshed": 6, "failed": 3,
                              "sources_dropped": ["mwx-dead"]}
            assert sum(1 for _, key in fake.asked if key == "mwx-live") == 6
            # The three it did reach are noted as unanswered, which is what
            # keeps them out of the next tick -- and nothing more than that.
            stopped = (await db.scalars(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == "mwx-dead",
                SourceTitleMapping.chapter_refresh_failed_at.is_not(None),
            ))).all()
            assert len(stopped) == 3
            assert {row.chapter_refresh_error for row in stopped} == {None}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_site_that_is_down_costs_its_mappings_nothing(monkeypatch):
    """A 522 is produced before the requested page is ever consulted.

    MangaPDF's origin went down behind Cloudflare and the sweep read every
    refusal as a fact about whichever mapping it happened to draw, putting it
    out of rotation for a week. Two a pass, seventy-two passes a day: the
    source would have gone invisible in nine days without one broken mapping
    anywhere in it.
    """
    engine, factory = await _factory()
    _install(monkeypatch, script={"mwx-dead": [_status(522)]})
    try:
        async with factory() as db:
            for n in range(6):
                await _map(db, "mwx-dead", tag=n)
            await db.commit()

            before = await _due(db, "mwx-dead")
            report = await _sweep(db, source_keys=["mwx-dead"], budget_per_source=6)

            assert report["failed"] == 2
            assert await _stamped(db, "mwx-dead") == []
            # And so the very same mappings are drawn next pass, which costs
            # nothing: any other title of this source would have failed the
            # same way, and the moment it answers these two succeed.
            assert await _due(db, "mwx-dead") == before
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_page_the_site_says_is_gone_still_earns_the_week(monkeypatch):
    """The opposite half, and the proof the cooldown was not simply deleted.

    A 404 arrives only after the site has looked the page up, so it is the
    one answer that really is about this mapping and no other.
    """
    engine, factory = await _factory()
    _install(monkeypatch, script={"mwx-moved": [_status(404)]})
    try:
        async with factory() as db:
            for n in range(6):
                await _map(db, "mwx-moved", tag=n)
            await db.commit()

            report = await _sweep(db, source_keys=["mwx-moved"], budget_per_source=6)

            assert report == {"refreshed": 0, "failed": 3,
                              "sources_dropped": ["mwx-moved"]}
            stamped = await _stamped(db, "mwx-moved")
            assert len(stamped) == 3
            assert {row.chapter_refresh_error for row in stamped} == {None}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_two_outages_in_a_row_stop_the_pass_for_that_source(monkeypatch):
    """Two: at three the guard was unreachable, at one it would be too eager.

    Three in a row can never be met by a source drawn two mappings a pass,
    which is every source outside SWEEP_BUDGET_OVERRIDES -- the guard against
    exactly this outage was dead code. Asking a second title is the smallest
    question that separates a site being down from one unlucky row.
    """
    engine, factory = await _factory()
    fake = _install(monkeypatch, script={"mwx-dead": [_status(503)]})
    try:
        async with factory() as db:
            for n in range(6):
                await _map(db, "mwx-dead", tag=n)
            for n in range(6):
                await _map(db, "mwx-live", tag=n)
            await db.commit()

            report = await _sweep(db, source_keys=["mwx-dead", "mwx-live"],
                                  budget_per_source=6)

            assert report == {"refreshed": 6, "failed": 2,
                              "sources_dropped": ["mwx-dead"]}
            assert sum(1 for _, key in fake.asked if key == "mwx-dead") == 2
            assert sum(1 for _, key in fake.asked if key == "mwx-live") == 6
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_one_bad_row_does_not_cost_a_large_source_its_tick(monkeypatch):
    """Consecutive, not cumulative -- and the counter resets on an answer.

    Dropping a source on its first outage would be cheap to write and wrong:
    mwx-mangabuff is drawn thirty mappings a pass, and one title the site
    stumbles over would take the other twenty-nine with it every pass, for as
    long as that title sat at the head of the queue.
    """
    engine, factory = await _factory()
    fake = _install(monkeypatch, script={"mwx-busy": [_status(503), None]})
    try:
        async with factory() as db:
            for n in range(6):
                await _map(db, "mwx-busy", tag=n)
            await db.commit()

            report = await _sweep(db, source_keys=["mwx-busy"], budget_per_source=6)

            assert report == {"refreshed": 5, "failed": 1, "sources_dropped": []}
            assert len(fake.asked) == 6
            assert await _stamped(db, "mwx-busy") == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_restricted_titles_do_not_consume_the_sweep_budget():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            await _map(db, "mwx-a", tag=1, content_rating="explicit")
            await _map(db, "mwx-a", tag=2, content_rating="suggestive")
            public = await _map(db, "mwx-a", tag=3, content_rating="mature")
            await db.commit()

            drawn = await _due(db, "mwx-a", limit=1)

        assert drawn == [(public.id, public.title_id)]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_source_can_be_paced_without_sleeping_after_the_last_title(
    monkeypatch,
):
    engine, factory = await _factory()
    fake = _install(monkeypatch)
    sleeps = AsyncMock()
    monkeypatch.setattr(source_sweep.asyncio, "sleep", sleeps)
    try:
        async with factory() as db:
            for n in range(3):
                await _map(db, "mwx-paced", tag=n)
            await db.commit()

            report = await source_sweep.sweep_sources(
                db,
                budget_per_source=3,
                min_age=timedelta(hours=24),
                retry_after=timedelta(days=7),
                source_keys=["mwx-paced"],
                min_source_interval_seconds=3,
            )

        assert report["refreshed"] == 3
        assert sleeps.await_count == 2
        assert all(call.args[0] <= 3 for call in sleeps.await_args_list)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_mapping_that_vanished_mid_pass_is_not_held_against_anyone(
    monkeypatch,
):
    """It was drawn and then deleted, so there is nothing left to punish.

    Counting it would let unrelated housekeeping drop a healthy source.
    """
    engine, factory = await _factory()
    fake = _install(monkeypatch, script={"mwx-a": [LookupError("mapping is gone")]})
    try:
        async with factory() as db:
            for n in range(4):
                await _map(db, "mwx-a", tag=n)
            await db.commit()

            report = await _sweep(db, source_keys=["mwx-a"], budget_per_source=4)

            assert report == {"refreshed": 0, "failed": 0, "sources_dropped": []}
            assert len(fake.asked) == 4
            assert await _stamped(db, "mwx-a") == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_manual_tick_sweeps_only_the_sources_it_was_given(monkeypatch):
    """The endpoint exists to measure one source's budget before fixing it.

    Called directly, the way the rest of this suite calls routes. The point of
    the test is the argument passing: a tick asked about one source must not
    quietly walk all twenty-five, because that is the difference between a
    four-minute measurement and an hour of somebody else's traffic.
    """
    from app.api.admin import sweep_chapters

    engine, factory = await _factory()
    fake = _install(monkeypatch)
    try:
        async with factory() as db:
            for n in range(4):
                await _map(db, "mwx-mangabuff", tag=n)
            await _map(db, "mwx-mangahere", tag=0)
            await db.commit()

            monkeypatch.setattr(
                source_sweep, "chapter_provider_registry",
                _Registry("mwx-mangabuff", "mwx-mangahere"),
            )
            report = await sweep_chapters(
                budget=3, sources="mwx-mangabuff", min_age_hours=24,
                retry_after_hours=24 * 7, current_user=None, db=db,
            )

        assert report["refreshed"] == 3
        assert report["sources"] == ["mwx-mangabuff"]
        assert {key for _, key in fake.asked} == {"mwx-mangabuff"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_manual_tick_refuses_a_source_it_cannot_sweep(monkeypatch):
    """A typo must not answer "0 refreshed", which reads as a dead source."""
    from app.api.admin import sweep_chapters
    from fastapi import HTTPException

    engine, factory = await _factory()
    _install(monkeypatch)
    try:
        async with factory() as db:
            await _map(db, "mwx-mangabuff", tag=0)
            await db.commit()
            monkeypatch.setattr(
                source_sweep, "chapter_provider_registry", _Registry("mwx-mangabuff"),
            )

            with pytest.raises(HTTPException) as raised:
                await sweep_chapters(
                    budget=3, sources="mwx-mangabuf", min_age_hours=24,
                    retry_after_hours=24 * 7, current_user=None, db=db,
                )
        assert raised.value.status_code == 400
        assert "mwx-mangabuf" in raised.value.detail
    finally:
        await engine.dispose()
