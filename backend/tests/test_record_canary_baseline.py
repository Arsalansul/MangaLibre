"""The one script that is allowed to write a canary's baseline by hand.

Everything here is about the two directions not being equal. Lowering the
accepted level of retired chapters tightens the guard and is always safe.
Raising it means telling the canary to stop mentioning chapters that are gone,
which is exactly what a bad rollout wants somebody to do by accident at two in
the morning. So the write is opt-in, the raise is opt-in on top of that, and
these pin both.

The one test that is not about refusing is the sixth: the row this writes has
to carry everything the daily digest reads off it, or the digest quietly
reports "none" for a day. That is the regression the obvious implementation --
write `baselines` and nothing else -- introduces, and it is silent.
"""
from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, LogicalChapter, SourceRelease, Title
from app.scripts.record_canary_baseline import (
    Refused,
    plan_baseline,
    record_baseline,
)
from app.services import canaries, canary_store


async def a_database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def _release(chapter, source, *, available=False, minutes_ago=24 * 60, language="ru"):
    return SourceRelease(
        logical_chapter_id=chapter,
        source_key=source,
        source_chapter_id=f"{source}-{chapter}-{language}-{int(available)}",
        language=language,
        is_available=available,
        updated_at=canaries._now() - timedelta(minutes=minutes_ago),
    )


async def a_catalogue(sessions, *releases):
    """Committed, because the measurement rolls its own session back."""
    async with sessions() as db:
        for release in releases:
            chapter = release.logical_chapter_id
            if await db.get(LogicalChapter, chapter) is None:
                db.add(Title(id=chapter, mangadex_id=f"md-{chapter}", title=f"Title {chapter}"))
                await db.flush()
                db.add(LogicalChapter(id=chapter, title_id=chapter, chapter_number=str(chapter)))
                await db.flush()
            db.add(release)
        await db.commit()


async def an_accepted_level(sessions, baselines, *, streaks=None, streak=0):
    """The row a previous pass would have left behind."""
    async with sessions() as db:
        await canary_store.write(
            db,
            canaries.ORPHAN_SIGNAL,
            observed={
                "baselines": dict(baselines),
                "streaks": dict(streaks or {key: 0 for key in baselines}),
                "settled": dict(baselines),
                "young": {},
                "measured_at": canaries._now().isoformat(),
            },
            streak=streak,
        )
        await db.commit()


async def running(sessions, *, write=False, accept_higher=False):
    """Plan, and write if asked -- the two halves the entry point puts together."""
    async with sessions() as db:
        plan = await plan_baseline(db, accept_higher=accept_higher)
        if write:
            await record_baseline(db, plan)
            await db.commit()
    return plan


async def reading(sessions):
    """On a session of its own: a row read back through the one that wrote it
    proves only that the session agrees with itself."""
    async with sessions() as db:
        return await canary_store.read(db, canaries.ORPHAN_SIGNAL)


@pytest.mark.asyncio
async def test_a_database_that_has_never_been_measured_takes_what_it_finds():
    sessions = await a_database()
    await a_catalogue(
        sessions,
        _release(1, "nyora-weebcentral"),
        _release(2, "nyora-weebcentral"),
        _release(3, "mwx-mangapoisk"),
    )

    plan = await running(sessions, write=True)

    assert plan["had_row"] is False
    row = await reading(sessions)
    assert row.observed["baselines"] == {"nyora-weebcentral": 2, "mwx-mangapoisk": 1}
    assert row.observed["streaks"] == {"nyora-weebcentral": 0, "mwx-mangapoisk": 0}
    assert row.streak == 0


@pytest.mark.asyncio
async def test_nothing_is_written_until_it_is_asked_to_write():
    """The default is a report. This is the whole safety of the script."""
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral"))

    plan = await running(sessions)

    assert plan["settled"] == {"nyora-weebcentral": 1}
    assert await reading(sessions) is None


@pytest.mark.asyncio
async def test_a_level_that_fell_is_accepted_without_being_asked_twice():
    """Downwards is always safe -- it can only make the canary quicker to speak."""
    sessions = await a_database()
    await an_accepted_level(sessions, {"nyora-weebcentral": 9})
    await a_catalogue(sessions, _release(1, "nyora-weebcentral"))

    await running(sessions, write=True)

    assert (await reading(sessions)).observed["baselines"] == {"nyora-weebcentral": 1}


@pytest.mark.asyncio
async def test_a_level_that_rose_is_refused_and_the_stored_row_is_untouched():
    """The bad-rollout case. Refusing is not enough; it must also change nothing."""
    sessions = await a_database()
    await an_accepted_level(sessions, {"nyora-weebcentral": 1})
    before = (await reading(sessions)).observed
    await a_catalogue(
        sessions,
        _release(1, "nyora-weebcentral"),
        _release(2, "nyora-weebcentral"),
        _release(3, "nyora-weebcentral"),
    )

    with pytest.raises(Refused) as refusal:
        await running(sessions, write=True)

    assert "nyora-weebcentral 1 -> 3" in str(refusal.value)
    assert (await reading(sessions)).observed == before


@pytest.mark.asyncio
async def test_a_level_that_rose_is_accepted_when_it_is_said_out_loud():
    sessions = await a_database()
    await an_accepted_level(sessions, {"nyora-weebcentral": 1})
    await a_catalogue(
        sessions,
        _release(1, "nyora-weebcentral"),
        _release(2, "nyora-weebcentral"),
    )

    plan = await running(sessions, write=True, accept_higher=True)

    assert plan["raised"] == ["nyora-weebcentral"]
    assert (await reading(sessions)).observed["baselines"] == {"nyora-weebcentral": 2}


@pytest.mark.asyncio
async def test_the_row_keeps_everything_the_daily_digest_reads():
    """`heartbeat.digest_lines` reads `settled`, not `baselines`.

    A script that writes only the baselines leaves the digest saying no
    chapters were retired -- for a day, in the one message whose contents
    nobody diffs against yesterday's.
    """
    sessions = await a_database()
    await a_catalogue(
        sessions,
        _release(1, "nyora-weebcentral"),
        # Inside the settle window: this is the re-upload tolerance, and it is
        # counted separately rather than not at all.
        _release(2, "nyora-weebcentral", minutes_ago=5),
    )

    await running(sessions, write=True)

    observed = (await reading(sessions)).observed
    assert observed["settled"] == {"nyora-weebcentral": 1}
    assert observed["young"] == {"nyora-weebcentral": 1}
    assert observed["measured_at"]
    assert set(observed) == {"baselines", "streaks", "settled", "young", "measured_at"}


@pytest.mark.asyncio
async def test_a_run_in_progress_is_ended_rather_than_left_to_expire():
    """A human accepted this level, so the streak stops now.

    Left in place it would keep counting towards the eight-pass automatic
    adoption and could raise the baseline again, unasked, two hours later.
    """
    sessions = await a_database()
    await an_accepted_level(
        sessions, {"nyora-weebcentral": 1}, streaks={"nyora-weebcentral": 5}, streak=5,
    )
    await a_catalogue(sessions, _release(1, "nyora-weebcentral"))

    await running(sessions, write=True)

    row = await reading(sessions)
    assert row.observed["streaks"] == {"nyora-weebcentral": 0}
    assert row.streak == 0


@pytest.mark.asyncio
async def test_it_writes_no_row_but_its_own():
    """Especially not a `pass.*` row.

    Those carry `last_success_at`, which is what the heartbeat judges this
    deployment by. A script that wrote one would be telling the dead-man's
    switch that a pass which never ran did run -- the single worst thing
    anything in this system could do.
    """
    sessions = await a_database()
    async with sessions() as db:
        await canary_store.write(
            db, "pass.source_feed_sync",
            observed={"last_success_at": "2020-01-01T00:00:00+00:00"}, streak=0,
        )
        await db.commit()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral"))

    await running(sessions, write=True, accept_higher=True)

    async with sessions() as db:
        untouched = await canary_store.read(db, "pass.source_feed_sync")
        assert untouched.observed == {"last_success_at": "2020-01-01T00:00:00+00:00"}
        assert await canary_store.read(db, canaries.RSS_SIGNAL) is None
        assert await canary_store.read(db, canaries.ORPHAN_SLOW_SIGNAL) is None


@pytest.mark.asyncio
async def test_a_source_with_nothing_retired_keeps_its_place_at_zero():
    """Pruning is a non-goal, and the reason is subtle enough to pin.

    A source with nothing retired returns no row from the query. Drop it from
    the baselines and it comes back later with one orphan, reading as a rise
    from nothing -- a rise the map invented by forgetting. `_judge_orphans`
    guards this with `settled.setdefault`; so must this.
    """
    sessions = await a_database()
    await an_accepted_level(sessions, {"nyora-weebcentral": 4, "mwx-mangapoisk": 0})
    await a_catalogue(sessions, _release(1, "nyora-weebcentral"))

    await running(sessions, write=True)

    assert (await reading(sessions)).observed["baselines"] == {
        "nyora-weebcentral": 1,
        "mwx-mangapoisk": 0,
    }
