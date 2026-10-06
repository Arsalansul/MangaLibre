"""Whether this deployment can be trusted to say it is alive.

Everything the canaries do travels over one Telegram channel and speaks only
when something is wrong, so the one thing none of them can report is their own
death: a scheduler that stopped, a loop that wedged, a token that was revoked.
In all three the site goes quiet, and quiet is what healthy looks like.

What is pinned here is therefore mostly about *not* speaking. A ping is
withheld when a pass has gone silent, when the clock on a pass cannot be read,
when the alert channel refused its last message, and when this code could not
reach the database to find out -- the last because a watch that swallows its
own errors would report a system it never managed to inspect as fine.

The one loud test in the file is the one saying the heartbeat never touches
Telegram. It is the rule a later contributor is most likely to improve away,
and improving it away would put the report of a dead channel on that channel.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

from time import monotonic

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app import main
from app.core.config import Settings
from app.models.models import Base
from app.services import canary_store, heartbeat, telegram
from app.services.telegram import Alert

PING_URL = "https://hc-ping.test/0000"

# Captured before anything patches the name, so a fake transport can still
# build a real client without calling itself.
_RealClient = httpx.AsyncClient

# Comfortably past the warm-up, which is where a missing row becomes evidence.
PAST_WARMUP = heartbeat.HEARTBEAT_WARMUP.total_seconds() + 60


async def a_database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def _configured(**overrides) -> Settings:
    return Settings(
        TELEGRAM_BOT_TOKEN="424242:test-token",
        TELEGRAM_ALERT_CHAT_ID="-1009876543210",
        **overrides,
    )


def _answering(handler, monkeypatch):
    """Point the module's Telegram client at a recorded transport."""
    monkeypatch.setattr(
        telegram,
        "_client",
        _RealClient(
            transport=httpx.MockTransport(handler),
            base_url="https://api.telegram.org",
        ),
    )


@pytest.fixture(autouse=True)
def _a_process_that_just_started():
    """Module state, cleared either side, as `forget_alerts` is.

    Without the reset a test that aged the process past the warm-up leaks
    that into every test after it, and the assertions about a new deployment
    start passing for the wrong reason.
    """
    heartbeat.forget_start()
    telegram.forget_alerts()
    yield
    heartbeat.forget_start()
    telegram.forget_alerts()


@pytest.fixture
def settled(monkeypatch):
    """A process up long enough for a missing row to be evidence."""
    monkeypatch.setattr(heartbeat, "_started", -PAST_WARMUP)


@pytest.fixture
def mute(monkeypatch):
    """A Telegram that fails the test if anything at all is said to it."""

    async def refuse(*args, **kwargs):
        raise AssertionError("the heartbeat must not speak to Telegram")

    monkeypatch.setattr(telegram, "send_alert", refuse)
    monkeypatch.setattr(telegram, "send_notice", refuse)
    return refuse


def _pinging(handler, monkeypatch):
    """Answer every outbound request from `handler`, opening no socket.

    `ping` builds its own short-lived client, so unlike `telegram` there is no
    module attribute to point at a mock transport.
    """

    def build(*args, **kwargs):
        kwargs.pop("timeout", None)
        return _RealClient(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", build)


async def a_pass_that_ran(db, job_id, ago=timedelta(minutes=1)):
    when = datetime.now(timezone.utc) - ago
    await canary_store.write(
        db,
        f"pass.{job_id}",
        observed={"last_success_at": when.isoformat()},
        streak=0,
    )
    await db.commit()


async def a_healthy_deployment(sessions, **ages):
    async with sessions() as db:
        for job_id in heartbeat.WATCHED_PASSES:
            await a_pass_that_ran(db, job_id, ago=ages.get(job_id, timedelta(minutes=1)))


# --- Deciding whether to ping ---


@pytest.mark.asyncio
async def test_a_new_deployment_pings_while_it_is_still_warming_up():
    """The sweep does not write its first row until twelve minutes in.

    Withholding on a missing row from the first tick would page somebody for
    the first quarter of an hour of every genuinely new deployment, and a
    switch that pages for a normal deploy is a switch somebody turns off.
    """
    sessions = await a_database()
    async with sessions() as db:
        assert await heartbeat.check(db) == []


@pytest.mark.asyncio
async def test_a_pass_that_has_never_reported_is_evidence_once_it_should_have(settled):
    """And it never stops being evidence.

    `canary_snapshots` is a table, so its rows outlive a restart: a missing
    one means a database that has never held that signal, not a process that
    has just come up. Tolerating it for ever would make a job that has never
    once run invisible for ever.
    """
    sessions = await a_database()
    async with sessions() as db:
        for job_id in heartbeat.WATCHED_PASSES[1:]:
            await a_pass_that_ran(db, job_id)
        reasons = await heartbeat.check(db)

    assert len(reasons) == 1
    assert heartbeat.WATCHED_PASSES[0] in reasons[0]


@pytest.mark.asyncio
async def test_one_silent_pass_is_not_saved_by_the_other_five(settled):
    sessions = await a_database()
    await a_healthy_deployment(
        sessions, source_feed_sync=heartbeat.PASS_MAX_SILENCE + timedelta(minutes=1)
    )
    async with sessions() as db:
        reasons = await heartbeat.check(db)

    assert len(reasons) == 1
    assert "source_feed_sync" in reasons[0]


@pytest.mark.asyncio
async def test_a_pass_just_inside_the_tolerance_still_pings(settled):
    """The boundary tolerates a slow-but-working pass on purpose.

    `record_pass` runs inside the job's `asyncio.timeout`, so the longest
    legitimate silence is one interval plus one deadline -- forty minutes for
    the catalogue sync. A tolerance below that pages for weather.
    """
    sessions = await a_database()
    await a_healthy_deployment(
        sessions, mwx_catalog_sync=heartbeat.PASS_MAX_SILENCE - timedelta(minutes=1)
    )
    async with sessions() as db:
        assert await heartbeat.check(db) == []


@pytest.mark.asyncio
async def test_the_memory_canary_is_not_expected_to_have_left_a_row(settled):
    """Exactly six rows is a healthy deployment, and the seventh pass has none.

    Its comparison lives in process memory because a restart destroys the
    thing it measures, so there is no row here to age and a missing one is not
    news. This is where that exclusion is enforced rather than argued.
    """
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    async with sessions() as db:
        assert await heartbeat.check(db) == []
        assert await canary_store.read(db, "pass.process_memory_check") is None
    assert "process_memory_check" not in heartbeat.WATCHED_PASSES


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "observed",
    [
        {},
        {"last_success_at": None},
        {"last_success_at": "the other day"},
        {"last_success_at": "2026-01-01T00:00:00"},
        "not a dict at all",
    ],
    ids=["missing", "null", "unparseable", "naive", "wrong-type"],
)
async def test_a_clock_that_cannot_be_read_is_not_evidence_of_health(settled, observed):
    """Every way the answer can fail to be one, and all of them are stale.

    The naive case is the subtle one: a timestamp carrying no timezone cannot
    be subtracted from an aware `now`, and the tempting repair -- assume UTC --
    would silently accept a reading written by a process whose clock meant
    something else.
    """
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    async with sessions() as db:
        await canary_store.write(db, "pass.name_key_drain", observed=observed, streak=0)
        await db.commit()
        reasons = await heartbeat.check(db)

    assert len(reasons) == 1
    assert "name_key_drain" in reasons[0]


@pytest.mark.asyncio
async def test_a_channel_that_refused_its_last_message_withholds_the_ping(
    settled, monkeypatch
):
    """Every pass can be perfect and this deployment still unable to say so.

    The mark has to be a recent one. It is a `monotonic()` reading, and since
    that failure now expires, a refusal far enough in the past is no longer
    evidence of anything -- which is the second half of this test.
    """
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    monkeypatch.setattr(telegram, "_alert_delivery_failed_at", monotonic())
    async with sessions() as db:
        reasons = await heartbeat.check(db)

    assert len(reasons) == 1
    assert "alert channel" in reasons[0]


@pytest.mark.asyncio
async def test_a_refusal_long_past_does_not_hold_the_ping_for_the_rest_of_the_day(
    settled, monkeypatch
):
    """The other half, and the one that used to be wrong.

    A healthy deployment sends nothing, so nothing clears the mark, so a
    single 500 from Telegram's edge withheld the ping until the next daily
    digest -- up to twenty-four hours of an external switch reporting a site
    that was never down. Stale evidence is not evidence.
    """
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    monkeypatch.setattr(
        telegram,
        "_alert_delivery_failed_at",
        monotonic() - telegram.DELIVERY_FAILURE_TTL_SECONDS - 1,
    )
    async with sessions() as db:
        assert await heartbeat.check(db) == []


@pytest.mark.asyncio
async def test_a_deploy_that_configured_no_alerts_is_still_healthy(settled, monkeypatch):
    """DISABLED is not a fault, and the case it resembles is not confusable.

    Nothing was attempted, so nothing was learned about the channel and there
    is nothing to withhold over. A revoked token looks entirely different from
    here: it is an HTTP 401, so it produces FAILED, which is the test below.
    """
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    monkeypatch.setattr(telegram, "get_settings", Settings)

    assert await telegram.send_alert("canary.example", "something") is Alert.DISABLED
    async with sessions() as db:
        assert await heartbeat.check(db) == []


@pytest.mark.asyncio
async def test_a_message_that_arrived_clears_an_earlier_failure(settled, monkeypatch):
    """Otherwise one refused message withholds every ping until a restart."""
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    monkeypatch.setattr(telegram, "get_settings", _configured)

    answers = [
        httpx.Response(401, text="unauthorized"),
        httpx.Response(200, json={"ok": True}),
    ]
    _answering(lambda request: answers.pop(0), monkeypatch)

    assert await telegram.send_alert("canary.example", "down") is Alert.FAILED
    async with sessions() as db:
        assert await heartbeat.check(db) != []

    assert await telegram.send_alert("canary.example", "down") is Alert.SENT
    async with sessions() as db:
        assert await heartbeat.check(db) == []

    await telegram.close_client()


@pytest.mark.asyncio
async def test_a_database_that_will_not_answer_withholds_rather_than_pings(
    monkeypatch, caplog
):
    """The one place in this codebase that must fail closed.

    A canary that swallows an error goes quiet and something else still
    watches. A heartbeat that swallows an error *pings*, and tells an external
    service that a system it never managed to inspect is fine.
    """

    class _Unreachable:
        async def __aenter__(self):
            raise RuntimeError("the database is gone")

        async def __aexit__(self, *exc):
            return False

    pinged = []

    async def ping():
        pinged.append(True)
        return True

    monkeypatch.setattr(main, "background_session", lambda: _Unreachable())
    monkeypatch.setattr(main.heartbeat, "ping", ping)
    with caplog.at_level("ERROR"):
        await main.heartbeat_job()

    assert pinged == []
    assert "no ping was sent" in caplog.text


@pytest.mark.asyncio
async def test_the_heartbeat_says_nothing_to_telegram_in_any_state(
    settled, mute, monkeypatch
):
    """The pinned rule, and the one most likely to be improved away.

    A heartbeat that alerted through the very channel whose death it exists to
    detect would be worthless in exactly the case it was built for. Driven
    here through all three states: healthy, withheld, and unable to decide.
    """
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    monkeypatch.setattr(main, "background_session", sessions)

    await main.heartbeat_job()

    async with sessions() as db:
        await canary_store.write(db, "pass.source_feed_sync", observed={}, streak=0)
        await db.commit()
    await main.heartbeat_job()

    monkeypatch.setattr(main, "background_session", _explodes)
    await main.heartbeat_job()


def _explodes():
    raise RuntimeError("nothing is available")


@pytest.mark.asyncio
async def test_with_no_switch_configured_the_check_still_runs_and_says_what_it_found(
    settled, monkeypatch, caplog
):
    """The reason the job is registered although `HEARTBEAT_PING_URL` is empty.

    The decision function is exercised in production from the first day, so it
    cannot rot between now and the day somebody picks a provider -- and the
    log shows an operator what the switch would have done before they pay.
    """
    sessions = await a_database()
    await a_healthy_deployment(
        sessions, source_chapter_sweep_mangabuff=(
            heartbeat.PASS_MAX_SILENCE + timedelta(minutes=5)
        )
    )
    monkeypatch.setattr(main, "background_session", sessions)
    monkeypatch.setattr(main, "settings", Settings())

    requested = []

    async def ping():
        requested.append(True)
        return False

    monkeypatch.setattr(main.heartbeat, "ping", ping)
    with caplog.at_level("WARNING"):
        await main.heartbeat_job()

    assert requested == []
    assert "withheld" in caplog.text
    assert "source_chapter_sweep" in caplog.text


@pytest.mark.asyncio
async def test_a_withheld_ping_is_silence_and_not_a_call_to_a_fail_endpoint(
    settled, monkeypatch
):
    """Several switch providers offer a `/fail` URL. This deliberately uses none.

    Silence is the mechanism because it is the only signal that still works
    when this process cannot make an HTTP request at all -- the container
    being dead, the loop being blocked, the network being gone -- and those
    are the headline cases. An operator who came to rely on an explicit
    failure call would get no page for any of them.
    """
    seen = []

    def record(request):
        seen.append(request)
        return httpx.Response(200)

    sessions = await a_database()
    await a_healthy_deployment(
        sessions, orphaned_release_check=heartbeat.PASS_MAX_SILENCE + timedelta(hours=2)
    )
    monkeypatch.setattr(main, "background_session", sessions)
    monkeypatch.setattr(main, "settings", Settings(HEARTBEAT_PING_URL=PING_URL))
    _pinging(record, monkeypatch)

    await main.heartbeat_job()

    assert seen == []


@pytest.mark.asyncio
async def test_a_healthy_deployment_calls_the_switch(settled, monkeypatch):
    """The other half of the test above: silence has to mean something."""
    seen = []

    def record(request):
        seen.append(str(request.url))
        return httpx.Response(200, text="OK")

    sessions = await a_database()
    await a_healthy_deployment(sessions)
    monkeypatch.setattr(main, "background_session", sessions)
    monkeypatch.setattr(main, "settings", Settings(HEARTBEAT_PING_URL=PING_URL))
    monkeypatch.setattr(
        heartbeat, "get_settings", lambda: Settings(HEARTBEAT_PING_URL=PING_URL)
    )
    _pinging(record, monkeypatch)

    await main.heartbeat_job()

    assert seen == [PING_URL]


@pytest.mark.asyncio
async def test_a_ping_the_network_refused_is_logged_without_the_url(monkeypatch, caplog):
    """The URL is a credential: whoever holds it can suppress the page.

    `telegram.redact` does not cover it -- that knows about the bot token and
    nothing else -- so this logs the exception class and never `str(exc)`,
    which for an `HTTPStatusError` carries the whole URL inside it.
    """

    def refuse(request):
        raise httpx.ConnectError(f"failed to connect to {PING_URL}", request=request)

    monkeypatch.setattr(
        heartbeat, "get_settings", lambda: Settings(HEARTBEAT_PING_URL=PING_URL)
    )
    _pinging(refuse, monkeypatch)

    with caplog.at_level("WARNING"):
        assert await heartbeat.ping() is False

    assert "ConnectError" in caplog.text
    assert PING_URL not in caplog.text


@pytest.mark.asyncio
async def test_a_switch_that_answered_an_error_is_not_a_ping_delivered(
    monkeypatch, caplog
):
    """A 404 from a mistyped URL would otherwise read as a healthy deployment."""
    monkeypatch.setattr(
        heartbeat, "get_settings", lambda: Settings(HEARTBEAT_PING_URL=PING_URL)
    )
    _pinging(lambda request: httpx.Response(404, text="no such check"), monkeypatch)

    with caplog.at_level("WARNING"):
        assert await heartbeat.ping() is False

    assert "404" in caplog.text
    assert PING_URL not in caplog.text


# --- Saying that this process came up ---


@pytest.fixture
def spoken(monkeypatch):
    """Everything said to the alert chat, tagged with how it was said."""
    said = []

    async def notice(text):
        said.append(("notice", text))
        return Alert.SENT

    async def alert(key, text):
        said.append((key, text))
        return Alert.SENT

    monkeypatch.setattr(telegram, "send_notice", notice)
    monkeypatch.setattr(telegram, "send_alert", alert)
    return said


@pytest.mark.asyncio
async def test_the_first_start_in_the_window_is_routine_and_not_an_alert(spoken):
    """A deploy is not a fault, and a warning mark on one trains the reader."""
    sessions = await a_database()
    async with sessions() as db:
        assert await heartbeat.report_start(db) is Alert.SENT

    assert len(spoken) == 1
    kind, text = spoken[0]
    assert kind == "notice"
    assert "started" in text


@pytest.mark.asyncio
async def test_a_container_that_keeps_restarting_says_so_with_the_count(
    spoken, monkeypatch
):
    """The only thing in this system watching for a crash loop.

    The count is in the text, against the rule the canaries follow, because
    here the throttle is a stored timestamp rather than a digest of the text
    -- so an escalating count is the signal rather than something that
    defeats the deduplication.
    """
    monkeypatch.setattr(heartbeat, "RESTART_REPORT_EVERY", timedelta(0))

    sessions = await a_database()
    for _ in range(3):
        async with sessions() as db:
            await heartbeat.report_start(db)

    assert [kind for kind, _ in spoken] == [
        "notice", "process.restarting", "process.restarting",
    ]
    assert "2 times" in spoken[1][1]
    assert "3 times" in spoken[2][1]


@pytest.mark.asyncio
async def test_a_crash_loop_cannot_flood_the_channel(spoken):
    """Telegram drops a bot at roughly 20 messages a minute into one group.

    A container restarting every thirty seconds would produce 120 an hour,
    and the messages that then get dropped are everybody else's.
    """
    sessions = await a_database()
    for _ in range(12):
        async with sessions() as db:
            await heartbeat.report_start(db)

    # One for the first start; the eleven after it all fall within
    # `RESTART_REPORT_EVERY` of it and say nothing at all.
    assert len(spoken) == 1


@pytest.mark.asyncio
async def test_the_in_memory_cooldown_is_not_what_throttles_this(spoken):
    """The record of a premise correction, kept so it is not deleted as spare.

    `telegram._alerts_said` is a module-level dict, so it is empty in every
    new process -- and a restarting process has never said anything. The
    cooldown that throttles every other message in this system throttles
    precisely nothing here; only the stored row can.
    """
    sessions = await a_database()
    async with sessions() as db:
        await heartbeat.report_start(db)

    # Exactly what a restart does to this module's state, and nothing else.
    telegram.forget_alerts()
    heartbeat.forget_start()
    assert telegram._alerts_said == {}

    async with sessions() as db:
        await heartbeat.report_start(db)

    assert len(spoken) == 1


@pytest.mark.asyncio
async def test_a_database_that_cannot_be_read_still_lets_this_say_it_started(
    spoken, monkeypatch, caplog
):
    """Fails open, the opposite of `check`, because the purpose here is to speak.

    A row that will not come back costs a less precise message -- reported as
    a first start rather than as the fourth -- and never a container that
    comes up silently.
    """

    async def unreadable(db, signal):
        raise RuntimeError("no row for you")

    monkeypatch.setattr(heartbeat.canary_store, "read", unreadable)

    sessions = await a_database()
    with caplog.at_level("ERROR"):
        async with sessions() as db:
            assert await heartbeat.report_start(db) is Alert.SENT

    assert len(spoken) == 1


@pytest.mark.asyncio
async def test_a_telegram_that_never_answers_does_not_hold_the_boot_open(monkeypatch):
    """The one thing here that runs before the port opens.

    The POST itself is already bounded by `TELEGRAM_TIMEOUT_SECONDS`, but a
    cold connection pool is not, and a boot that hangs on its own
    announcement is a worse outage than a missing announcement.
    """

    async def never(text):
        await asyncio.sleep(60)

    sessions = await a_database()
    monkeypatch.setattr(telegram, "send_notice", never)
    monkeypatch.setattr(heartbeat, "STARTUP_REPORT_DEADLINE", 0.05)

    async def announce():
        # The same shape `lifespan` uses, because what is pinned here is that
        # the deadline is around the whole of it rather than the send alone.
        try:
            async with asyncio.timeout(heartbeat.STARTUP_REPORT_DEADLINE):
                async with sessions() as db:
                    await heartbeat.report_start(db)
        except Exception:
            return "gave up"
        return "sent"

    assert await asyncio.wait_for(announce(), 5) == "gave up"


# --- The daily digest ---


@pytest.fixture
def lock_is_ours(monkeypatch):
    """Redis is not running in the test image; grant the lock."""

    def held(name, ttl=300):
        class _Held:
            async def __aenter__(self):
                return True

            async def __aexit__(self, *exc):
                return False

        return _Held()

    monkeypatch.setattr(main.redis_lock_manager, "lock", held)


@pytest.mark.asyncio
async def test_the_digest_names_every_pass_and_when_it_last_succeeded():
    sessions = await a_database()
    await a_healthy_deployment(sessions, name_key_drain=timedelta(hours=3))
    async with sessions() as db:
        text = "\n".join(await heartbeat.digest_lines(db))

    for job_id in heartbeat.WATCHED_PASSES:
        assert job_id in text
    assert "3h00m" in text


@pytest.mark.asyncio
async def test_the_digest_is_sent_on_a_day_when_everything_is_wrong(
    monkeypatch, lock_is_ours
):
    """It is proof of delivery first and a report second.

    A digest suppressed when things look bad is a digest that goes missing at
    the one moment its absence would be read as calm -- and with it goes the
    only regular test that the bot can still reach anybody.
    """
    said = []

    async def notice(text):
        said.append(text)
        return Alert.SENT

    sessions = await a_database()
    monkeypatch.setattr(main, "background_session", sessions)
    monkeypatch.setattr(main.telegram, "send_notice", notice)

    await main.send_daily_digest_job()

    assert len(said) == 1
    # Nothing has ever run in this database, and the digest says so rather
    # than deciding there is nothing worth sending.
    assert "has never reported" in said[0]


@pytest.mark.asyncio
async def test_a_digest_too_long_for_telegram_is_cut_rather_than_dropped(monkeypatch):
    """A digest naming four of six passes is still proof the bot can speak."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    seen = []

    def record(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    _answering(record, monkeypatch)

    assert await telegram.send_notice("x" * (telegram.MESSAGE_LIMIT + 500)) is Alert.SENT
    assert len(json.loads(seen[0].content)["text"]) == telegram.MESSAGE_LIMIT

    await telegram.close_client()


@pytest.mark.asyncio
async def test_a_digest_telegram_refused_is_what_the_heartbeat_then_reads(
    settled, monkeypatch, lock_is_ours
):
    """The integration that justifies the digest's existence.

    A healthy system sends no alerts, so nothing ever learns that the channel
    stopped working. One forced delivery a day is what closes that: when it
    fails, the flag is set and the next ping is withheld.
    """
    sessions = await a_database()
    await a_healthy_deployment(sessions)
    monkeypatch.setattr(main, "background_session", sessions)
    monkeypatch.setattr(telegram, "get_settings", _configured)
    _answering(lambda request: httpx.Response(403, text="bot was kicked"), monkeypatch)

    async with sessions() as db:
        assert await heartbeat.check(db) == []

    await main.send_daily_digest_job()

    async with sessions() as db:
        reasons = await heartbeat.check(db)
    assert len(reasons) == 1
    assert "alert channel" in reasons[0]

    await telegram.close_client()
