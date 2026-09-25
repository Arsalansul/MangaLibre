"""When a pass is in enough trouble to be worth saying so.

The canaries replace a shell script that ran on the host and printed to a
terminal somebody had to be looking at. What is pinned here is what that
script knew and a log line does not: that a condition has held for two passes
running, that it held across the restart in between, and that it has stopped.

The bias throughout is towards silence. One bad pass says nothing; a recovery
says nothing; a fault that is already known says nothing further. The two
things that must speak are a condition reaching its second pass and the set of
sources in it changing.
"""
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, LogicalChapter, SourceRelease, Title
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


@pytest.fixture
def alerts(monkeypatch):
    """Everything `record_pass` tried to say, in order."""
    said = []

    async def record(key, text):
        said.append((key, text))

    monkeypatch.setattr(canaries.telegram, "send_alert", record)
    return said


def a_feed_report(*sources):
    """What `walk_source_feeds` hands back: the error as well as the source."""
    return {
        "refreshed": 53, "filed": 0, "failed": 0, "up_to_date": 17,
        "sources_failed": [{"source": key, "error": "timed out"} for key in sources],
    }


def a_sweep_report(*sources):
    """What `sweep_sources` hands back: a bare key, the reason already logged."""
    return {"refreshed": 95, "failed": 4, "sources_dropped": list(sources)}


@pytest.mark.asyncio
async def test_one_bad_pass_is_recorded_and_not_reported(alerts):
    """A source that timed out once is a source having a bad minute."""
    sessions = await a_database()
    async with sessions() as db:
        await canaries.record_pass(db, "source_feed_sync", a_feed_report("mangadex"))

    assert alerts == []
    async with sessions() as db:
        snapshot = await canary_store.read(db, "pass.source_feed_sync")
        assert snapshot.streak == 1
        assert snapshot.observed["sources_failed"] == ["mangadex"]


@pytest.mark.asyncio
async def test_the_same_trouble_twice_running_is_reported_once(alerts):
    sessions = await a_database()
    for _ in range(3):
        async with sessions() as db:
            await canaries.record_pass(
                db, "source_feed_sync", a_feed_report("mangadex", "mwx-mangapoisk")
            )

    # Three passes, one call: the third produced exactly the text the second
    # did, and `send_alert` is what turns an identical text into silence. The
    # assertion that matters is therefore the one below it.
    assert len(alerts) == 2
    assert alerts[0] == alerts[1]


@pytest.mark.asyncio
async def test_the_text_carries_the_sources_and_not_the_count(alerts):
    """A number that grows every pass would defeat the cooldown entirely.

    `send_alert` stays quiet only while the text is unchanged. "for 3 passes",
    then "for 4 passes", is a new message every twenty minutes about a fault
    already reported -- which is how an alert chat becomes one nobody reads.
    """
    sessions = await a_database()
    for _ in range(4):
        async with sessions() as db:
            await canaries.record_pass(db, "source_feed_sync", a_feed_report("mangadex"))

    assert len({text for _, text in alerts}) == 1
    key, text = alerts[0]
    assert key == "canary.pass.source_feed_sync"
    assert "source_feed_sync" in text
    assert "mangadex" in text
    assert "could not be read" in text


@pytest.mark.asyncio
async def test_a_changed_set_of_sources_is_news(alerts):
    """One source failing and five failing are not the same condition."""
    sessions = await a_database()
    for report in (a_feed_report("mangadex"),
                   a_feed_report("mangadex"),
                   a_feed_report("mangadex", "mwx-mangabuff")):
        async with sessions() as db:
            await canaries.record_pass(db, "source_feed_sync", report)

    # Two calls, not three: the first pass is still inside the streak and says
    # nothing at all. What matters is that the second and third do not say the
    # same thing, because identical text is exactly what `send_alert` swallows.
    texts = [text for _, text in alerts]
    assert len(texts) == 2
    assert texts[0] != texts[1]
    assert "mwx-mangabuff" not in texts[0]
    assert "mwx-mangabuff" in texts[1]


@pytest.mark.asyncio
async def test_the_same_sources_in_another_order_are_not_news(alerts):
    """The pass reports them in whatever order it reached them."""
    sessions = await a_database()
    for report in (a_feed_report("mangadex", "mwx-mangabuff"),
                   a_feed_report("mangadex", "mwx-mangabuff"),
                   a_feed_report("mwx-mangabuff", "mangadex")):
        async with sessions() as db:
            await canaries.record_pass(db, "source_feed_sync", report)

    assert len({text for _, text in alerts}) == 1


@pytest.mark.asyncio
async def test_a_streak_reaches_two_across_the_restart_between_the_passes(alerts):
    """This is the whole reason the reading is in the database.

    A container restarting between two bad passes is not evidence that things
    are well -- it is one of the things that goes wrong. Counted in memory,
    the restart would reset the streak, and a fault that restarts the process
    every twenty minutes would never be reported at all.
    """
    sessions = await a_database()
    async with sessions() as db:
        await canaries.record_pass(db, "source_chapter_sweep", a_sweep_report("mwx-mangahere"))
    assert alerts == []

    # The process that counted the first pass is gone. Nothing in `canaries`
    # holds state between calls, so a fresh session is as much of a restart as
    # this test can stage; the reading it reads back was written by the
    # process before it.
    async with sessions() as db:
        await canaries.record_pass(db, "source_chapter_sweep", a_sweep_report("mwx-mangahere"))

    assert len(alerts) == 1
    assert "mwx-mangahere" in alerts[0][1]
    assert "was dropped" in alerts[0][1]


@pytest.mark.asyncio
async def test_a_clean_pass_in_between_resets_the_count(alerts):
    """Two bad passes with a good one between them are two bad minutes."""
    sessions = await a_database()
    for report in (a_sweep_report("mwx-mangahere"),
                   a_sweep_report(),
                   a_sweep_report("mwx-mangahere")):
        async with sessions() as db:
            await canaries.record_pass(db, "source_chapter_sweep", report)

    assert alerts == []
    async with sessions() as db:
        assert (await canary_store.read(db, "pass.source_chapter_sweep")).streak == 1


@pytest.mark.asyncio
async def test_a_recovery_is_logged_and_not_alerted(alerts, caplog):
    """Nobody needs waking to be told that something stopped happening.

    This one also holds a trap worth naming. The recovery is recognised by
    comparing against the previous reading, and the write that records this
    pass goes through the same session -- so it hands back the same ORM object
    and updates it in place. Read the old count after the write and every
    recovery looks like a pass that was always fine.
    """
    sessions = await a_database()
    for report in (a_feed_report("mangadex"), a_feed_report("mangadex")):
        async with sessions() as db:
            await canaries.record_pass(db, "source_feed_sync", report)
    assert len(alerts) == 1

    with caplog.at_level("INFO"):
        async with sessions() as db:
            await canaries.record_pass(db, "source_feed_sync", a_feed_report())

    assert len(alerts) == 1
    assert "clear again" in caplog.text


@pytest.mark.asyncio
async def test_every_pass_records_when_it_last_got_to_the_end(alerts):
    """Not for the alert -- for the heartbeat, which asks whether it ran at all.

    A pass that stopped being scheduled reports nothing, fails nothing and
    raises nothing. The only evidence is a stamp that stopped moving.
    """
    sessions = await a_database()
    async with sessions() as db:
        await canaries.record_pass(db, "name_key_drain")

    async with sessions() as db:
        snapshot = await canary_store.read(db, "pass.name_key_drain")
        assert snapshot.observed["last_success_at"]
        assert snapshot.streak == 0
    assert alerts == []


@pytest.mark.asyncio
async def test_a_pass_nobody_watches_is_recorded_and_never_alerted(alerts):
    """The catalogue passes report failed sources too, and it is not a fault.

    A catalogue source that will not answer delays the discovery of titles
    nobody has asked for. The checklist does not call that grounds for putting
    the previous image back, so it does not get a message at three in the
    morning.
    """
    sessions = await a_database()
    for _ in range(3):
        async with sessions() as db:
            await canaries.record_pass(
                db, "mwx_catalog_sync",
                {"discovered": 0, "sources_failed": [{"source": "mwx-yagami", "error": "503"}]},
            )

    assert alerts == []
    async with sessions() as db:
        snapshot = await canary_store.read(db, "pass.mwx_catalog_sync")
        assert snapshot.streak == 0
        assert "sources_failed" not in snapshot.observed


@pytest.mark.asyncio
async def test_a_canary_that_cannot_be_recorded_does_not_fail_the_pass(
    alerts, monkeypatch, caplog
):
    """The pass's real work is already done and committed by this point.

    Raising here would mean the thing watching for trouble is the thing that
    caused it -- and it would do so on the very pass whose report says
    something is wrong.
    """
    async def refuses(db, signal):
        raise RuntimeError("the table is not there")

    monkeypatch.setattr(canaries.canary_store, "read", refuses)
    sessions = await a_database()
    with caplog.at_level("ERROR"):
        async with sessions() as db:
            await canaries.record_pass(db, "source_feed_sync", a_feed_report("mangadex"))

    assert alerts == []
    assert "source_feed_sync" in caplog.text


@pytest.mark.asyncio
async def test_the_reading_is_committed_before_anything_is_sent(monkeypatch):
    """A Telegram that will not answer must not cost the streak.

    The count is what makes the next pass's judgement possible. If it were
    written after the send, an unreachable bot would leave every pass looking
    like the first one -- and the second pass, the one that is supposed to
    speak, would never arrive.
    """
    sessions = await a_database()
    seen = {}

    async def look(key, text):
        async with sessions() as other:
            snapshot = await canary_store.read(other, "pass.source_feed_sync")
            seen["streak"] = snapshot.streak if snapshot else None

    monkeypatch.setattr(canaries.telegram, "send_alert", look)
    for _ in range(2):
        async with sessions() as db:
            await canaries.record_pass(db, "source_feed_sync", a_feed_report("mangadex"))

    assert seen["streak"] == 2

# -- Retired chapters ------------------------------------------------------
#
# The condition is "a chapter a reader could open yesterday and cannot open
# today, anywhere". Almost everything in here exists to keep that sentence
# from degrading into "a row whose is_available is false", which on the live
# catalogue is twenty-five thousand rows of which three matter.


def _release(chapter, source, *, available, minutes_ago=24 * 60, language="ru"):
    return SourceRelease(
        logical_chapter_id=chapter,
        source_key=source,
        source_chapter_id=f"{source}-{chapter}-{language}-{int(available)}",
        language=language,
        is_available=available,
        updated_at=canaries._now() - timedelta(minutes=minutes_ago),
    )


async def a_catalogue(sessions, *releases):
    """Rows that are committed, because the measurement rolls its session back.

    `_measure_orphans` ends its own read transaction on the way out, so
    anything a test left uncommitted would be discarded before the canary ever
    saw it. The parent rows are here because the diagnostic joins through
    `logical_chapters` to name a title, and a fixture without them would let
    that join silently return nothing.
    """
    async with sessions() as db:
        for release in releases:
            chapter = release.logical_chapter_id
            if await db.get(LogicalChapter, chapter) is None:
                db.add(Title(id=chapter, mangadex_id=f"md-{chapter}", title=f"Title {chapter}"))
                await db.flush()
                db.add(
                    LogicalChapter(
                        id=chapter, title_id=chapter, chapter_number=str(chapter)
                    )
                )
                await db.flush()
            db.add(release)
        await db.commit()


async def a_pass(sessions):
    """One tick of the job, on a session of its own, as the scheduler runs it."""
    async with sessions() as db:
        await canaries.check_orphaned_releases(db)


async def reading(sessions, signal=None):
    async with sessions() as db:
        return await canary_store.read(db, signal or canaries.ORPHAN_SIGNAL)


@pytest.mark.asyncio
async def test_a_chapter_another_source_still_carries_is_not_counted(alerts):
    """The measure the shell watchman used would have said two here.

    Of every release marked unavailable on the live catalogue, all but three
    are chapters a reader can still open somewhere else -- the source dropped
    it, the title did not lose it. A canary whose ordinary reading is five
    digits is one nobody looks at twice.
    """
    sessions = await a_database()
    await a_catalogue(
        sessions,
        _release(1, "nyora-asurascans", available=False),
        _release(1, "mangadex", available=True),
        _release(2, "nyora-asurascans", available=False),
    )
    await a_pass(sessions)

    assert (await reading(sessions)).observed["settled"] == {"nyora-asurascans": 1}
    assert alerts == []


@pytest.mark.asyncio
async def test_a_sibling_in_another_language_does_not_save_it(alerts):
    """The chapter list is built per language, so the loss is per language.

    A Russian release retired while an English one survives is a chapter that
    vanished from the Russian tab. On the live catalogue this distinction is
    the whole difference between three and four: the honest definition costs
    one row, which is a price worth paying for a number that means what it
    says.
    """
    sessions = await a_database()
    await a_catalogue(
        sessions,
        _release(1, "nyora-weebcentral", available=False, language="ru"),
        _release(1, "mangadex", available=True, language="en"),
    )
    await a_pass(sessions)

    assert (await reading(sessions)).observed["settled"] == {"nyora-weebcentral": 1}


@pytest.mark.asyncio
async def test_a_re_upload_is_held_back_until_it_has_settled(alerts, monkeypatch):
    """The MangaDex gap: retired at 06:45, back at 07:05, the same row both times.

    In between it is a chapter with no available sibling and no way to tell it
    from a real loss except by waiting. The waiting is done in the query rather
    than in the alerting rule, which is why the same rows read as nothing
    through a sixty-minute window and as one orphan through a ten-minute one.
    The window is the entire difference.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "mangadex", available=False, minutes_ago=30))

    await a_pass(sessions)
    snapshot = await reading(sessions)
    assert snapshot.observed["settled"] == {"mangadex": 0}
    assert snapshot.observed["young"] == {"mangadex": 1}

    monkeypatch.setattr(canaries, "ORPHAN_SETTLE", timedelta(minutes=10))
    await a_pass(sessions)
    snapshot = await reading(sessions)
    assert snapshot.observed["settled"] == {"mangadex": 1}
    assert snapshot.observed["young"] == {"mangadex": 0}


@pytest.mark.asyncio
async def test_the_first_reading_is_adopted_without_a_word(alerts):
    """Nothing to compare against is not the same as nothing being wrong.

    This is also why signal 5 has to ship at least one release before the
    rollout it guards: the first pass after it starts sets the level it will
    defend, so a first pass on an image that has already done damage adopts
    the damage as normal and the canary is born blind.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    for _ in range(3):
        await a_pass(sessions)

    assert alerts == []
    assert (await reading(sessions)).observed["baselines"] == {"nyora-weebcentral": 1}


@pytest.mark.asyncio
async def test_a_rise_speaks_on_the_second_pass_and_not_the_first(alerts):
    """Two passes running, as the deploy checklist words every other criterion."""
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)

    await a_catalogue(sessions, _release(2, "nyora-weebcentral", available=False))
    await a_pass(sessions)
    assert alerts == []

    await a_pass(sessions)
    assert len(alerts) == 1
    key, said = alerts[0]
    assert key == f"canary.{canaries.ORPHAN_SIGNAL}"
    assert "nyora-weebcentral" in said


@pytest.mark.asyncio
async def test_a_level_that_rose_once_and_stayed_put_keeps_speaking(alerts):
    """The rule I very nearly shipped goes silent here, and this is the case.

    Judging a rise against the previous reading alone makes 1 -> 2 -> 2 -> 2
    quiet from the second pass on, because two is not more than two. The
    regression is permanent, the reader is still missing the chapter, and the
    canary has decided the matter is closed. The baseline is the last level
    somebody accepted, not the last level observed.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)

    await a_catalogue(sessions, _release(2, "nyora-weebcentral", available=False))
    for _ in range(3):
        await a_pass(sessions)

    assert len(alerts) == 2
    assert alerts[0] == alerts[1]


@pytest.mark.asyncio
async def test_the_text_says_where_to_look_and_carries_no_numbers(alerts):
    """A count in the text would be a new message on every pass it moved.

    `send_alert` stays quiet only while the text is unchanged, so a growing
    number defeats the cooldown completely and reports an already-known fault
    every fifteen minutes until somebody mutes the chat -- taking the other
    five signals with it.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)

    for chapter in (2, 3, 4, 5):
        await a_catalogue(sessions, _release(chapter, "nyora-weebcentral", available=False))
        await a_pass(sessions)

    assert alerts, "a growing count must reach the alert at all"
    assert len({said for _, said in alerts}) == 1


@pytest.mark.asyncio
async def test_a_recovery_lowers_the_guard_at_once(alerts, caplog):
    """A count that comes back down is accepted immediately, and silently.

    Immediately, because the returning chapter is the outcome the canary
    wanted; silently, because a recovery is not news anybody needs at three in
    the morning. It goes in the log, where it can be read next to whatever was
    done about it.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)
    await a_catalogue(sessions, _release(2, "nyora-weebcentral", available=False))
    await a_pass(sessions)

    async with sessions() as db:
        returned = await db.scalar(
            select(SourceRelease).where(SourceRelease.logical_chapter_id == 2)
        )
        returned.is_available = True
        await db.commit()

    with caplog.at_level("INFO"):
        await a_pass(sessions)

    assert alerts == []
    assert "accepted level" in caplog.text
    snapshot = await reading(sessions)
    assert snapshot.observed["baselines"] == {"nyora-weebcentral": 1}
    assert snapshot.observed["streaks"] == {"nyora-weebcentral": 0}


@pytest.mark.asyncio
async def test_a_level_nobody_explains_is_eventually_adopted(alerts, caplog):
    """The answer to "who turns this off".

    Without adoption the canary is correct and unusable: a message an hour for
    ever until somebody runs SQL by hand during a rollout, which is a chore
    that does not get done. The adoption is loud in the log precisely because
    it is the canary lowering its own guard without being asked to.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)
    await a_catalogue(sessions, _release(2, "nyora-weebcentral", available=False))

    with caplog.at_level("WARNING"):
        for _ in range(canaries.ORPHAN_ADOPT_AFTER_PASSES):
            await a_pass(sessions)

    assert "without anyone saying why" in caplog.text
    snapshot = await reading(sessions)
    assert snapshot.observed["baselines"] == {"nyora-weebcentral": 2}
    assert snapshot.observed["streaks"] == {"nyora-weebcentral": 0}

    # And the guard is back on at the new level: another chapter still speaks.
    alerts.clear()
    await a_catalogue(sessions, _release(3, "nyora-weebcentral", available=False))
    await a_pass(sessions)
    await a_pass(sessions)
    assert len(alerts) == 1


@pytest.mark.asyncio
async def test_a_source_that_drops_out_of_the_result_keeps_its_baseline(alerts):
    """A source with nothing retired returns no row from the group-by at all.

    Forget it, and its next single orphan reads as a first reading and is
    adopted in silence -- the map would have lost the source's history by
    looking away for one pass.
    """
    sessions = await a_database()
    await a_catalogue(
        sessions,
        _release(1, "mwx-mangapoisk", available=False),
        _release(2, "mwx-mangapoisk", available=False),
    )
    await a_pass(sessions)
    assert (await reading(sessions)).observed["baselines"] == {"mwx-mangapoisk": 2}

    async with sessions() as db:
        for row in (await db.scalars(select(SourceRelease))).all():
            row.is_available = True
        await db.commit()

    await a_pass(sessions)
    snapshot = await reading(sessions)
    assert snapshot.observed["settled"] == {"mwx-mangapoisk": 0}
    assert snapshot.observed["baselines"] == {"mwx-mangapoisk": 0}


@pytest.mark.asyncio
async def test_the_baselines_reach_the_database_and_not_only_this_process(alerts):
    """The trap that would have hidden until the next restart.

    `canary_store.write` assigns straight onto the row and the JSON column is
    not a MutableDict. Hand it back the same dict mutated in place and
    SQLAlchemy has nothing to compare: no UPDATE is emitted, the baselines look
    right for as long as the process lives, and the database keeps the first
    pass's numbers for ever. Read from a third session, which shares no
    identity map with either pass that wrote.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)
    await a_catalogue(sessions, _release(2, "nyora-weebcentral", available=False))
    await a_pass(sessions)
    await a_pass(sessions)

    async with sessions() as third:
        snapshot = await canary_store.read(third, canaries.ORPHAN_SIGNAL)
        assert snapshot.observed["settled"] == {"nyora-weebcentral": 2}
        assert snapshot.observed["baselines"] == {"nyora-weebcentral": 1}
        assert snapshot.observed["streaks"] == {"nyora-weebcentral": 2}


@pytest.mark.asyncio
async def test_the_alert_leaves_examples_in_the_log(alerts, caplog):
    """What the message cannot carry, and what somebody woken up starts from.

    A source key alone does not distinguish one title losing forty chapters
    from forty titles losing one, and those are not the same incident.

    The examples have to answer the same question the count did. A chapter
    another source still carries, or one still inside the settle window, is not
    something to go and look at -- listing it would send the reader after a row
    the canary itself decided was fine.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)

    await a_catalogue(
        sessions,
        _release(2, "nyora-weebcentral", available=False),
        _release(3, "nyora-weebcentral", available=False),
        _release(3, "mangadex", available=True),
        _release(4, "nyora-weebcentral", available=False, minutes_ago=5),
    )
    await a_pass(sessions)
    with caplog.at_level("ERROR"):
        await a_pass(sessions)

    assert alerts, "the examples belong to the alerting path"
    assert "nyora-weebcentral title=2" in caplog.text
    assert "title=3" not in caplog.text, "another source still carries it"
    assert "title=4" not in caplog.text, "it has not settled yet"


@pytest.mark.asyncio
async def test_the_examples_stop_at_twenty(alerts, caplog):
    """The bound is the whole reason this is allowed to run at all.

    Unbounded, the same query that found twenty-five thousand retired rows on
    the live catalogue would put them in a single log line, and a diagnostic
    would have become an incident of its own.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-asurascans", available=False))
    await a_pass(sessions)

    await a_catalogue(
        sessions,
        *(_release(n, "nyora-asurascans", available=False) for n in range(2, 28)),
    )
    await a_pass(sessions)
    with caplog.at_level("ERROR"):
        await a_pass(sessions)

    assert alerts
    assert f"({canaries.ORPHAN_EXAMPLE_LIMIT} of them shown)" in caplog.text


@pytest.mark.asyncio
async def test_the_examples_never_cost_the_alert(alerts, monkeypatch, caplog):
    """A diagnostic that takes down the alert it explains has it backwards.

    Guarded twice: the query runs after the message is away, and it swallows
    its own failure. The first of those is what this pins -- replace the whole
    function with one that raises, and the alert still goes out.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))
    await a_pass(sessions)
    await a_catalogue(sessions, _release(2, "nyora-weebcentral", available=False))
    await a_pass(sessions)

    async def refuses(db, sources, cutoff):
        raise RuntimeError("the join is not there")

    monkeypatch.setattr(canaries, "_log_examples", refuses)
    with caplog.at_level("ERROR"):
        await a_pass(sessions)

    assert len(alerts) == 1


@pytest.mark.asyncio
async def test_the_measurement_is_timed_on_a_signal_of_its_own(alerts, monkeypatch):
    """Two slow passes and not one: the first after a restart reads cold.

    The cold start is tolerated by construction rather than by a threshold
    chosen loose enough to cover it, which is the bargain every other signal
    here makes.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "mangadex", available=False))
    monkeypatch.setattr(canaries, "ORPHAN_QUERY_SLOW_SECONDS", 0)

    await a_pass(sessions)
    assert alerts == []
    assert (await reading(sessions, canaries.ORPHAN_SLOW_SIGNAL)).streak == 1

    await a_pass(sessions)
    assert [key for key, _ in alerts] == [f"canary.{canaries.ORPHAN_SLOW_SIGNAL}"]
    assert not any(c.isdigit() for c in alerts[0][1]), (
        "a duration in the text would be a fresh message on every pass"
    )


@pytest.mark.asyncio
async def test_a_measurement_back_under_its_threshold_is_logged_not_alerted(
    alerts, monkeypatch, caplog
):
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "mangadex", available=False))
    monkeypatch.setattr(canaries, "ORPHAN_QUERY_SLOW_SECONDS", 0)
    for _ in range(2):
        await a_pass(sessions)
    assert len(alerts) == 1

    monkeypatch.setattr(canaries, "ORPHAN_QUERY_SLOW_SECONDS", 10.0)
    with caplog.at_level("INFO"):
        await a_pass(sessions)

    assert len(alerts) == 1
    assert "back under its threshold" in caplog.text


def test_the_measurement_is_bounded_by_the_database_and_not_by_us():
    """Cancelling a long asyncpg query poisons the connection it was using.

    Every other background pass answers its own deadline by disposing of the
    whole background pool, and a canary cannot afford that remedy: it would
    take the pool out from under the work it exists to watch. So the bound is
    server-side -- which is the one thing SQLite cannot be told, and the reason
    the prelude is dialect-keyed data rather than a branch. SQLite runs the
    loop zero times and PostgreSQL once, so there is no code path production
    takes that this suite does not.
    """
    prelude = canaries.ORPHAN_QUERY_PRELUDE["postgresql"][0]
    assert "SET LOCAL" in prelude
    assert "statement_timeout" in prelude
    assert "sqlite" not in canaries.ORPHAN_QUERY_PRELUDE


@pytest.mark.asyncio
async def test_a_cancelled_measurement_invents_no_baseline(alerts, caplog):
    """A statement timeout is not a reading, and must not become one.

    It is also not a poisoned connection -- the cancellation happens on the
    server and the session stays usable -- so it is caught before the handler
    that disposes of the pool, and the pass still records how long it took.
    """
    sessions = await a_database()
    await a_catalogue(sessions, _release(1, "nyora-weebcentral", available=False))

    class Cancelled(DBAPIError):
        def __init__(self):
            self.orig = type("orig", (), {"sqlstate": canaries.QUERY_CANCELED})()

    async def times_out(db, cutoff):
        await db.rollback()
        raise Cancelled()

    original = canaries._measure_orphans
    canaries._measure_orphans = times_out
    try:
        with caplog.at_level("WARNING"):
            await a_pass(sessions)
    finally:
        canaries._measure_orphans = original

    assert alerts == []
    assert "statement timeout" in caplog.text
    assert await reading(sessions) is None, "a pass that measured nothing adopts nothing"
    assert await reading(sessions, canaries.ORPHAN_SLOW_SIGNAL) is not None


@pytest.mark.asyncio
async def test_a_canary_that_cannot_measure_does_not_fail_the_job(alerts, monkeypatch, caplog):
    """Same bargain as `record_pass`: the watch never takes down the work."""
    sessions = await a_database()

    async def refuses(db, cutoff):
        raise RuntimeError("the index is not there")

    monkeypatch.setattr(canaries, "_measure_orphans", refuses)
    with caplog.at_level("ERROR"):
        await a_pass(sessions)

    assert alerts == []
    assert "orphaned-release canary" in caplog.text
