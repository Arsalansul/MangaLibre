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
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base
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
