"""Whether this deployment is alive, said in a way that survives it not being.

Six canaries now speak when something is wrong. They share one failure, and it
is the failure that makes an alerting system worthless rather than merely
incomplete: **silence means nothing.** If the scheduler stops, if the event
loop wedges, if the bot token is revoked, if the alert chat id is wrong, every
one of them goes quiet -- and a quiet channel is exactly what a healthy site
looks like. Nobody is woken, and nobody has any way to notice they were not.

This module is the answer, and the boundary it keeps with `canaries` is by
audience rather than by subject:

* `canaries` judges *what a pass saw* and speaks to a person, through Telegram.
* this judges *whether the passes ran, whether this process came up, and
  whether the channel still works*, and speaks to a machine by falling silent.

That has one consequence worth stating before anything else, because it is the
rule a later contributor is most likely to improve away. **Staleness must never
become a seventh Telegram canary.** A pass that has stopped has, in nearly
every case, already produced a `job.*.error`, `.missed` or `.overran` alert
from `report_job_trouble`; alerting on staleness as well would be a duplicate
on every day it works. And the cases where it has *not* -- a dead scheduler, a
wedged loop, a revoked token -- are precisely the cases where Telegram is the
channel that cannot be trusted to carry the news. So `ping` never touches
Telegram, and `report_start` and `digest_lines` never touch the ping URL.

The external half is a dead-man's switch: a URL that expects to be called every
few minutes and pages someone when the calls stop. Silence is the signal, on
purpose -- it is the only design that still works when this process cannot make
an HTTP request at all, which covers the container being dead, the loop being
blocked and the network being gone. Several providers offer an explicit `/fail`
endpoint; this deliberately does not use one, because an operator who comes to
rely on an explicit failure signal gets no page for the headline case.

`HEARTBEAT_PING_URL` ships empty and the job is registered anyway. The check
still runs and logs whenever it *would* have withheld, so the decision function
is exercised in production from the first day and cannot rot between now and
the day somebody picks a provider.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.services import canaries, canary_store, telegram

logger = logging.getLogger(__name__)

# The passes that leave a row behind. Chapter sweeping has five independent
# rows so one slow source group cannot hide the health of the other four.
#
# `process_memory_check` is deliberately absent. Its comparison lives in
# process memory because a restart destroys the thing it measures, so it writes
# no row -- there is nothing here to age, and a missing one would not be news.
#
# Kept in step with the scheduler by a test rather than by a shared data
# structure: `test_background_jobs` asserts that the registered interval jobs,
# less the three that write no row, are exactly this tuple. An eighth pass
# added without an expectation fails there, and so does a renamed job.
WATCHED_PASSES = (
    "mwx_catalog_sync",
    "mwx_catalog_metadata_sync",
    "source_feed_sync",
    "name_key_drain",
    "source_chapter_sweep_mangabuff",
    "source_chapter_sweep_mangapoisk",
    "source_chapter_sweep_remanga",
    "source_chapter_sweep_other",
    "source_chapter_sweep_mangadex",
    "orphaned_release_check",
    "rating_seed_import",
    "home_shelf_refresh",
)

# How long one pass may say nothing before the ping is withheld.
#
# One number for all passes rather than a mapping, because the arithmetic gives
# them the same operational threshold. The largest legitimate silence per pass
# is one interval plus one deadline -- `record_pass` is called *inside* the
# `asyncio.timeout` block, so a pass that reaches its deadline writes no row at
# all -- and that comes to: catalogue 15 + 25 = 40 minutes, metadata 5 + 25 =
# 30, feed 20 + 10 = 30, sweep 20 + 10 = 30, drain 5 + 10 = 15, rating seed
# 10 + 5 = 15, orphan check 15 + a fraction. Any tolerance that does not page
# for weather is therefore at least 40, which is at or above twice every
# interval in this deployment.
#
# The rating seed pass is the one that can be silent for a reason none of this
# arithmetic covers: an operator running `app/scripts/seed_ratings.py` holds
# its lock for hours. That is why its job records a pass when it stands down
# rather than returning like the others -- the silence would otherwise page
# somebody for work they started themselves.
#
# Below 40 this withholds on a slow catalogue source, which is a page for
# weather, and a switch that pages for weather is a switch somebody turns off.
# Well above 45 and a stopped scheduler goes unreported for that long on top of
# whatever grace the external switch adds. The five minutes of slack is one
# tick of the heartbeat, not a fudge factor.
#
# What it does *not* tolerate, on purpose, is a pass that hits its deadline
# twice running. That is not a slow source; it is work that is not reaching its
# end, and by then `report_job_trouble` has sent `overran` alerts that nobody
# acted on. Escalating to the person who is not reading Telegram is the point.
#
# Two things move this number. Raising any `*_JOB_TIMEOUT_SECONDS` in `main`
# raises the worst legitimate silence with it; and moving a `record_pass` call
# outside its timeout block would silently change what this measures from "the
# pass finished" to "the pass started", which is a different question.
PASS_MAX_SILENCE = timedelta(minutes=45)

# How long after this process starts before a *missing* row is evidence.
#
# It applies far more rarely than it looks. `canary_snapshots` is a table, not
# process state, so the rows survive restarts: an ordinary deploy finds all six
# and is judged on staleness from its first tick. A row is missing only on a
# database that has never held these signals -- a genuinely new deployment, or
# a newly added job id.
#
# The latest any of the six can legitimately write its first row is the sweep
# at +12 minutes plus its 10-minute deadline, or the catalogue pass at +5 with
# a 25-minute one: about half an hour. Shorter than that and the first hour of
# every new deployment pages somebody. Longer costs nothing but detection
# latency, once, for a pass that has never run at all.
#
# Equal to `PASS_MAX_SILENCE` today by arithmetic rather than by identity.
# They answer different questions and must be free to move apart.
HEARTBEAT_WARMUP = timedelta(minutes=45)

# One outbound request to a third party, on a five-minute cadence. Long enough
# that a slow provider is not read as a failed ping; far short of the interval,
# so a hung switch cannot stack requests even if `max_instances` were relaxed.
# The same figure `TELEGRAM_TIMEOUT_SECONDS` carries, for the same reason.
HEARTBEAT_TIMEOUT_SECONDS = 10.0

# The span the restart count is reported over. An hour is the unit an operator
# thinks in during a bad deploy, and it matches `TELEGRAM_ALERT_COOLDOWN_SECONDS`
# so that the two throttles here do not describe two different lengths of
# patience for the same kind of trouble.
RESTART_WINDOW = timedelta(hours=1)

# What stops a crash loop from taking the alert channel down with it.
#
# Nothing else can. `telegram._alerts_said` is per-process, so a process that
# has just started has never said anything and its cooldown suppresses nothing
# -- the throttle has to be the stored timestamp below. Telegram itself limits
# a bot to roughly 20 messages a minute into one group, and a container
# restarting every thirty seconds would produce 120 an hour; the messages that
# get dropped are then everybody else's. At one per ten minutes the count in
# the text escalates, the channel survives, and an operator watching a deploy
# sees the second message within a coffee.
RESTART_REPORT_EVERY = timedelta(minutes=10)

# The whole budget for announcing the start, because this is the one thing here
# that runs before the port opens. The Telegram POST is already bounded at
# `TELEGRAM_TIMEOUT_SECONDS`; a cold pool connect is not, and a boot that hangs
# on its own announcement is a worse outage than a missing announcement.
STARTUP_REPORT_DEADLINE = 15.0

START_SIGNAL = "process.started"

# When this process came up, for the warm-up above and for the digest's uptime.
# `monotonic` rather than the wall clock: the question is how long this process
# has been running, and a clock that an NTP step can move backwards answers a
# different one.
_started = time.monotonic()


def forget_start() -> None:
    """Treat this process as having just started, as a restart would.

    Named for `telegram.forget_alerts` and `canaries.forget_readings`, and
    needed for the same reason: module state, which without this leaks a
    warm-up that has already expired into every test after the first.
    """
    global _started
    _started = time.monotonic()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _age(observed: object) -> timedelta | None:
    """How long ago a pass last reached its end, or None if it will not say.

    `last_success_at` rather than the `observed_at` column, because it is
    written by the process that ran the pass and it means "got to the end",
    which is the question being asked. `observed_at` is written by any write.

    None for every way the answer can fail to be one: no dict, no key, not a
    string, not parseable, or parseable but naive. The caller treats None as
    stale, which inverts this file's neighbours on purpose -- see `check`.
    """
    if not isinstance(observed, dict):
        return None
    raw = observed.get("last_success_at")
    if not isinstance(raw, str):
        return None
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if when.tzinfo is None:
        return None
    return _now() - when


async def check(db: AsyncSession) -> list[str]:
    """Every reason this deployment should not be reported as healthy.

    Empty means ping. Anything in it means stay silent and let the external
    switch page somebody.

    **This function fails closed, and that is a deliberate departure from
    everything around it.** `canaries.record_pass` swallows its exceptions
    because a canary that takes down the pass it watches has become the
    outage; here the opposite is true. A canary that swallows an error goes
    quiet and something else still watches. A heartbeat that swallows an error
    *pings* -- it tells an external service that a system it did not manage to
    inspect is fine, and that is the one thing this must never say. So the
    caller catches, and treats a raised exception as a withheld ping.

    Two things fall out of that for free. A database that cannot be reached
    withholds automatically, because the read raises, so no separate liveness
    probe is needed. And a clock that cannot be read -- a missing, unparseable
    or naive `last_success_at` -- is stale rather than fresh, because an
    unreadable clock is not evidence of health.
    """
    reasons: list[str] = []
    settled = time.monotonic() - _started >= HEARTBEAT_WARMUP.total_seconds()

    for job_id in WATCHED_PASSES:
        snapshot = await canary_store.read(db, f"pass.{job_id}")
        if snapshot is None:
            # Tolerated during the warm-up only, and only on a database that
            # has never held this row -- see `HEARTBEAT_WARMUP`.
            if settled:
                reasons.append(f"{job_id} has never reported")
            continue
        age = _age(snapshot.observed)
        if age is None:
            reasons.append(f"{job_id} did not say when it last succeeded")
        elif age > PASS_MAX_SILENCE:
            reasons.append(f"{job_id} last succeeded {_ago(age)} ago")

    if telegram.delivery_is_failing():
        # The channel, not the work. Everything above could be perfect and
        # this deployment would still be unable to tell anyone about the first
        # thing that was not.
        reasons.append("the alert channel refused the last message sent to it")
    return reasons


def _ago(age: timedelta) -> str:
    minutes = int(age.total_seconds() // 60)
    if minutes < 90:
        return f"{minutes} min"
    return f"{minutes // 60}h{minutes % 60:02d}m"


async def ping() -> bool:
    """Tell the external switch this deployment is alive. Returns whether it went.

    A short-lived client per call on purpose: one request every five minutes
    gains nothing from a pooled connection, and a module-level client is one
    more thing `lifespan`'s shutdown has to remember to close.

    The URL is a credential -- anyone holding it can suppress the page -- so
    the class and the status code go to the log and never `str(exc)`, which
    for an `HTTPStatusError` carries the whole URL in it. `telegram.redact`
    does not help here; it knows about the bot token and nothing else.
    """
    settings = get_settings()
    url = settings.HEARTBEAT_PING_URL.strip()
    if not url:
        return False
    try:
        async with httpx.AsyncClient(timeout=HEARTBEAT_TIMEOUT_SECONDS) as client:
            response = await client.get(url)
    except httpx.HTTPError as exc:
        logger.warning("The heartbeat could not be sent: %s", type(exc).__name__)
        return False
    if response.status_code >= 400:
        logger.warning("The heartbeat switch refused the ping: HTTP %s", response.status_code)
        return False
    return True


async def report_start(db: AsyncSession) -> telegram.Alert:
    """Say that this process came up, and say it louder if it keeps coming up.

    A container restarting in a loop is reported by nothing else in this
    system: the passes never run long enough to complain, and the canaries
    take their comparison from a table that a healthy-looking process rewrites
    each time. This is the only thing watching for it.

    **And it covers only part of it.** In production the command is `python
    init_db.py && uvicorn ...`, so a container that cannot reach the database,
    or whose schema step fails, or that raises on import, never reaches
    `lifespan` and never sends this. What this reports is a loop that gets as
    far as the application coming up -- an OOM kill, a failure after startup.
    What covers the rest is the heartbeat's silence, which ships dormant.

    The throttle is the stored row and not `send_alert`'s cooldown, and that
    is not a belt-and-braces choice: `telegram._alerts_said` is per-process,
    and a process that has just started has never said anything, so the
    cooldown would suppress precisely nothing. Hence also the count in the
    text, against the rule everywhere else in this module's neighbours -- with
    a timestamp doing the throttling, an escalating count is the whole signal.

    Fails *open*, the opposite of `check`, and for the same reason stated the
    other way round: the purpose of this message is to speak. A row that
    cannot be read still gets the routine notice, and nothing is written.
    """
    now = _now()
    name = socket.gethostname()
    settings = get_settings()
    where = f"{settings.APP_NAME} {settings.APP_VERSION} on {name}"

    try:
        snapshot = await canary_store.read(db, START_SIGNAL)
    except Exception:
        logger.exception("The start could not be read back, so it is being reported as a first")
        return await telegram.send_notice(f"\U0001f7e2 {where} started")

    recent, spoke_at = _recent_starts(snapshot.observed if snapshot else None, now)
    recent.append(now.isoformat())

    if len(recent) == 1:
        text, alert = f"\U0001f7e2 {where} started", None
    elif spoke_at is not None and now - spoke_at < RESTART_REPORT_EVERY:
        text, alert = None, None
    else:
        text = (
            f"{where} has started {len(recent)} times in the last "
            f"{int(RESTART_WINDOW.total_seconds() // 60)} minutes"
        )
        alert = "process.restarting"

    observed = {"starts": recent, "spoke_at": (now if text else spoke_at)}
    observed["spoke_at"] = observed["spoke_at"].isoformat() if observed["spoke_at"] else None
    try:
        await canary_store.write(db, START_SIGNAL, observed=observed, streak=len(recent))
        await db.commit()
    except Exception:
        logger.exception("The start could not be recorded; the next one will read as a first")

    if text is None:
        logger.warning(
            "Restart %s in the last %s; the alert chat was told less than %s ago",
            len(recent), RESTART_WINDOW, RESTART_REPORT_EVERY,
        )
        return telegram.Alert.REPEATED
    if alert is None:
        return await telegram.send_notice(text)
    return await telegram.send_alert(alert, text)


def _recent_starts(observed: object, now: datetime) -> tuple[list[str], datetime | None]:
    """The starts still inside the window, and when this last spoke about them.

    Anything unreadable is dropped rather than raised on, because this is on
    the boot path: a row written by an older version of this code must cost a
    less precise message, never a container that will not come up.
    """
    if not isinstance(observed, dict):
        return [], None
    cutoff = now - RESTART_WINDOW
    recent = []
    for raw in observed.get("starts") or []:
        try:
            when = datetime.fromisoformat(str(raw))
        except ValueError:
            continue
        if when.tzinfo is not None and when > cutoff:
            recent.append(when.isoformat())
    spoke_at = None
    raw = observed.get("spoke_at")
    if isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            parsed = None
        if parsed is not None and parsed.tzinfo is not None:
            spoke_at = parsed
    return recent, spoke_at


async def digest_lines(db: AsyncSession) -> list[str]:
    """The once-a-day report, as lines.

    Its first job is not the report. **This message is the heartbeat's probe
    of its own channel.** Everything else here learns that Telegram has stopped
    working only by trying to send something, and a healthy system sends
    nothing -- so a token revoked on a quiet week is invisible until the first
    real fault, which is the day it must not be. One forced delivery a day
    fixes that with a detection latency of up to 24 hours, which is worth
    saying plainly rather than letting a reader assume better. The proper fix
    is a `getMe` call, which validates the token and the chat without sending
    anything; it is one more Telegram code path and it is not bought for a
    mechanism that ships dormant.

    That is also why it is sent unconditionally, including on a day when
    everything is wrong. A digest suppressed when things look bad is a digest
    that goes missing exactly when its absence would be misread as quiet.
    """
    settings = get_settings()
    uptime = timedelta(seconds=int(time.monotonic() - _started))
    lines = [
        f"\U0001f4c5 {settings.APP_NAME} {settings.APP_VERSION} on {socket.gethostname()}",
        f"Up {uptime}, last {len(WATCHED_PASSES)} passes:",
    ]
    for job_id in WATCHED_PASSES:
        snapshot = await canary_store.read(db, f"pass.{job_id}")
        if snapshot is None:
            lines.append(f"  {job_id}: has never reported")
            continue
        age = _age(snapshot.observed)
        when = "at a time it would not say" if age is None else f"{_ago(age)} ago"
        trouble = f", failing {snapshot.streak} passes running" if snapshot.streak else ""
        lines.append(f"  {job_id}: {when}{trouble}")

    orphans = await canary_store.read(db, canaries.ORPHAN_SIGNAL)
    if orphans is not None and isinstance(orphans.observed, dict):
        # The settled counts per source, which is the reading the alert is
        # judged on. Sources at zero are left out: on the live catalogue one
        # source carries the count and eighteen would carry a zero, and a
        # daily message listing eighteen zeroes is a daily message nobody
        # finishes reading.
        settled = orphans.observed.get("settled")
        named = [
            f"{key} {count}"
            for key, count in sorted((settled or {}).items())
            if count
        ] if isinstance(settled, dict) else []
        lines.append(
            "Chapters retired with no replacement: "
            + (", ".join(named) if named else "none")
        )
    return lines
