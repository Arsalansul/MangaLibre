"""What the recurring passes saw, and whether it is worth waking someone.

Until now this job was done by a shell script on the host: every five minutes
it ran a query, diffed the answer against the previous one in a file, and
printed a line nobody was watching unless they had the terminal open. It knew
things the log does not -- that a number has moved, that it has been wrong
twice running -- and it knew them only as long as that terminal lived.

This is the same idea inside the process that has the answers, with the diff
kept in the database (`canary_store`) and the shouting done by Telegram. The
division is deliberate: `canary_store` remembers, `telegram.send_alert` speaks
and stays quiet, and this module is the only place that decides what counts as
wrong.

Nothing here may fail a pass. A canary exists to report that the work is in
trouble; a canary that takes the work down with it has become the outage.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.models import LogicalChapter, SourceRelease
from app.services import canary_store, telegram

logger = logging.getLogger(__name__)

# One pass in trouble is weather. Two running is a fault.
#
# The deploy checklist names both of the conditions below, and names both of
# them with "two passes in a row" -- for a reason worth keeping. A source that
# times out once is a source having a bad minute, and the pass twenty minutes
# later says so by not mentioning it. Alerting on the first occurrence would
# turn the alert chat into a log of every awkward minute every source has,
# which is the same as turning it off.
PASSES_BEFORE_ALERTING = 2

# Which line of a pass's report means something is wrong, and what to call it.
#
# Only two passes are listed, and the catalogue passes are deliberately absent
# although they report `sources_failed` too. A catalogue source that cannot be
# read delays the discovery of titles nobody has asked for yet; a feed source
# that cannot be read means chapters are not arriving, and a swept source that
# was dropped means its markup has changed under us. Those two are what the
# checklist calls grounds for putting the previous image back, so those two are
# what is worth a message at three in the morning.
COMPLAINTS = {
    "source_feed_sync": ("sources_failed", "could not be read"),
    "source_chapter_sweep": ("sources_dropped", "was dropped after repeated failures"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _named(entries) -> list[str]:
    """The source keys out of one complaint, whichever shape reported it.

    The feed reports `{"source": ..., "error": ...}`, because for a source that
    would not answer the error is the only clue to why. The sweep reports a
    bare key, because by then the reason is already three warnings up the log.
    Neither shape is worth changing for the sake of this function.

    Sorted and deduplicated, and that is load-bearing rather than tidy: the
    text built from this list is what `send_alert` hashes to decide whether it
    has already said this. The same two sources in the other order would read
    as news and buy another message.
    """
    names = []
    for entry in entries:
        names.append(str(entry.get("source", "?")) if isinstance(entry, dict) else str(entry))
    return sorted(set(names))


async def record_pass(db: AsyncSession, job_id: str, report: dict | None = None) -> None:
    """Note that `job_id` reached its end, and check what it had to say.

    Called from the pass itself, on the pass's own session, after its work is
    done and reported. Never raises: the alternative is a canary that fails a
    pass which had just succeeded.
    """
    try:
        await _record_pass(db, job_id, report or {})
    except Exception:
        logger.exception("The canary for %s could not be recorded", job_id)
        try:
            # The pass's work is already committed; this only clears whatever
            # the failed write left behind, so the session is usable again.
            await db.rollback()
        except Exception:
            logger.exception("The session could not be cleared after %s", job_id)


async def _record_pass(db: AsyncSession, job_id: str, report: dict) -> None:
    signal = f"pass.{job_id}"
    complaint, phrase = COMPLAINTS.get(job_id, (None, ""))
    names = _named(report.get(complaint) or []) if complaint else []

    previous = await canary_store.read(db, signal)
    # Read out now, not after the write. `canary_store.write` looks the same
    # row up on the same session and gets back this very object, so the moment
    # it runs, `previous.streak` is the new count -- and the recovery below
    # would be comparing this pass against itself.
    was_failing = previous is not None and bool(previous.streak)
    # A clean pass resets the count rather than decrementing it. Two bad
    # passes with a good one between them are two bad minutes, not a fault
    # that has been going on for an hour.
    streak = (previous.streak if previous is not None else 0) + 1 if names else 0

    observed = {"last_success_at": _now().isoformat()}
    if complaint:
        observed[complaint] = names
    await canary_store.write(db, signal, observed=observed, streak=streak)
    # Committed here, before anything is sent. The streak is what makes the
    # next pass's judgement possible, and it must survive a Telegram that is
    # unreachable, a container that is being restarted, and this process
    # losing the argument with the OOM killer thirty seconds from now.
    await db.commit()

    if not names:
        if was_failing:
            # INFO, not an alert. Nobody needs waking to be told that a thing
            # they were told about has stopped happening, and an alert channel
            # that reports recoveries is one that reports twice as often.
            logger.info("%s: %s is clear again", job_id, complaint)
        return

    if streak < PASSES_BEFORE_ALERTING:
        logger.info(
            "%s: %s -- %s; one more pass like this and it is an alert",
            job_id, complaint, ", ".join(names),
        )
        return

    # The streak count is deliberately not in the text. It grows by one every
    # pass, and a message whose text changes every pass is a message the
    # cooldown can never suppress -- the fault would be reported every twenty
    # minutes until someone muted the chat. What does belong in it is the list
    # of sources: that changing is genuine news, and it should speak at once.
    message = (
        f"{job_id}: {', '.join(names)} {phrase} in "
        f"{PASSES_BEFORE_ALERTING} or more passes running"
    )
    await telegram.send_alert(f"canary.{signal}", message)


# -- Retired chapters ------------------------------------------------------
#
# The fifth rollback criterion, and the one the shell watchman got wrong. It
# counted every release with `is_available = false`, which on the live
# catalogue is 25081 rows -- and of those, 25078 are chapters a reader can
# still open, because another source carries the same logical chapter. The
# number it printed was 25081 and the number that costs anybody anything was
# three. A canary whose ordinary reading is five digits is one nobody looks at.
#
# So the question asked here is narrower: a retired release with no available
# release of the same logical chapter *in the same language*. The language
# clause is not decoration -- `stored_title_chapters` builds the list per
# language, so a Russian release retired while an English one survives is a
# chapter that vanished from the Russian tab. On the live catalogue it is the
# difference between three and four, which is the whole argument for using the
# honest definition: it costs one row.
#
# Two things this deliberately does not see. A release on a source key no
# longer in `registered_capabilities` is unreadable even while `is_available`
# is true, and it still counts here as a surviving sibling -- fixing that in
# SQL would turn every row of a provider into an orphan the moment somebody
# removed it from the registry, and page a person for a deliberate code
# change. And `teams.py` lets an administrator unpublish a local release by
# hand; that is a human decision this will report as a fault.

# How long a release must have sat retired before it counts as lost.
#
# MangaDex re-uploads. The old release goes `is_available = false` and the
# replacement arrives minutes later under the same `source_chapter_id`, so the
# very same row flips back -- the checklist records one such gap at twenty
# minutes. In between there is genuinely no available sibling, and a re-upload
# is indistinguishable from a loss except by waiting.
#
# The waiting is therefore done in the query rather than in the alerting rule.
# A grace counted in passes would make the interval load-bearing -- change the
# schedule and the tolerance silently changes with it -- and would want a
# per-source exception list that nobody would ever review. Counted in time it
# is one number, it is the same for every source, and it is stated in the unit
# the observation was made in.
ORPHAN_SETTLE = timedelta(minutes=60)

# When a level nobody has explained becomes the level we live with.
#
# Without this the canary is correct and unusable. A count that rises and stays
# put is above its baseline for ever, so it alerts for ever -- once an hour,
# which is what the send cooldown paces it to -- until somebody runs the
# baseline script by hand. During a rollout, nobody will, and an alert that
# cannot be turned off is one that gets the whole channel muted, and
# takes every other signal with it.
#
# Eight passes is two hours at this job's interval. By then the alert has been
# sent, repeated once when the cooldown lapsed, and not acted on; the level has
# been accepted in practice, so it is accepted here, loudly enough to leave a
# trace in the log. A leak that is still growing says so again two passes after
# each adoption.
ORPHAN_ADOPT_AFTER_PASSES = 8

# How many example chapters the alert path writes to the log. Twenty is
# enough to see whether the loss is one title, one language or one source,
# and few enough that a source with twenty-five thousand retired rows
# cannot turn a diagnostic into an incident of its own.
ORPHAN_EXAMPLE_LIMIT = 20

# Long enough that only a real regression reaches it: roughly twenty times the
# 37 ms the measurement takes on the live catalogue, and comfortably under the
# statement timeout below, so the soft signal always speaks before the hard one
# cancels anything.
ORPHAN_QUERY_SLOW_SECONDS = 10.0

# The one thing here that PostgreSQL and SQLite cannot both be told, kept as
# data rather than as a branch. SQLite runs the loop over this zero times and
# PostgreSQL runs it once, so there is no code path that production takes and
# the suite does not -- the same reason `canary_store.write` reads before it
# writes instead of reaching for ON CONFLICT.
#
# `SET LOCAL` and not `SET`: it must die with the transaction rather than
# outlive it on a pooled connection and silently apply to whatever borrows that
# connection next.
ORPHAN_QUERY_PRELUDE = {"postgresql": ("SET LOCAL statement_timeout = '30s'",)}

# PostgreSQL's code for a statement cancelled by that timeout.
#
# Worth matching exactly rather than catching the class. `OperationalError`
# also carries a connection that has genuinely died, and the two want opposite
# treatment: every background pass answers that one by disposing of the whole
# background pool. A query that merely ran long leaves its connection perfectly
# healthy, and dumping the pool over it would be this canary causing an outage
# to report that there might be one.
QUERY_CANCELED = "57014"

ORPHAN_SIGNAL = "releases.orphaned"
ORPHAN_SLOW_SIGNAL = "releases.orphaned.slow"


async def _measure_orphans(db: AsyncSession, cutoff: datetime) -> dict[str, dict[str, int]]:
    """Count, per source, the chapters that retired and were not replaced.

    Two counts and not one. `settled` retired before the cutoff and is what
    gets judged; `young` retired after it and is the re-upload window, held
    back deliberately. Both are recorded, because the settle window is the
    assumption most likely to be quietly wrong: if something ever starts
    rewriting retired rows, every orphan looks young for ever and this goes
    silent, which is the worst way it could fail. A row reading `settled: 0,
    young: 4000` says that has happened, at a glance, to whoever looks.

    The cutoff is computed in Python rather than written as `now() - interval`
    so that it is portable and so a test can move the clock -- which is the
    only way the re-upload tolerance can be tested at all.

    Counted per source key, and that is for the person reading the alert, not
    arithmetic: orphanhood belongs to the logical chapter, so one chapter
    retired on two sources is counted by both. The number says where to look.
    It is not a count of chapters lost.
    """
    for statement in ORPHAN_QUERY_PRELUDE.get(db.bind.dialect.name, ()):
        await db.execute(text(statement))

    available = aliased(SourceRelease)
    sibling = select(1).where(
        available.logical_chapter_id == SourceRelease.logical_chapter_id,
        available.language == SourceRelease.language,
        available.is_available,
    )
    rows = await db.execute(
        select(
            SourceRelease.source_key,
            func.count().filter(SourceRelease.updated_at <= cutoff),
            func.count().filter(SourceRelease.updated_at > cutoff),
        )
        .where(~SourceRelease.is_available, ~sibling.exists())
        .group_by(SourceRelease.source_key)
    )
    measured = {
        source_key: {"settled": settled, "young": young}
        for source_key, settled, young in rows
    }
    # The reading is done, and the statement timeout ends with the transaction
    # that carried it. Closing it here keeps those thirty seconds off the
    # canary's own write, which is the one statement in this job that must not
    # be cancelled.
    await db.rollback()
    return measured


async def check_orphaned_releases(db: AsyncSession) -> None:
    """Measure the retired chapters and decide whether the level is news.

    Never raises, for the reason `record_pass` does not: this runs on a
    schedule beside five passes that do the actual work, and a watch that can
    take the process down has become the thing worth watching.
    """
    try:
        await _check_orphaned_releases(db)
    except Exception:
        logger.exception("The orphaned-release canary could not be recorded")
        try:
            await db.rollback()
        except Exception:
            logger.exception("The session could not be cleared after the orphan check")


async def _check_orphaned_releases(db: AsyncSession) -> None:
    started = time.monotonic()
    # One cutoff for the whole pass. The measurement and the diagnostic
    # that explains it have to be asking the same question, or the
    # examples logged would be drawn from a slightly different set than
    # the count that raised the alarm.
    cutoff = _now() - ORPHAN_SETTLE
    try:
        measured = await _measure_orphans(db, cutoff)
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != QUERY_CANCELED:
            raise
        # Cancelled at the statement timeout. There is no reading to judge, so
        # the baselines are left exactly as they were -- adopting anything from
        # a pass that failed to measure would be inventing a number.
        await db.rollback()
        logger.warning("The orphan measurement was cancelled at its statement timeout")
        await _record_measurement_time(db, time.monotonic() - started)
        return

    await _record_measurement_time(db, time.monotonic() - started)
    await _judge_orphans(db, measured, cutoff)


async def _record_measurement_time(db: AsyncSession, elapsed: float) -> None:
    """How long the measurement took, on its own signal and its own count.

    Separate from the orphan count because it is a different fault with a
    different remedy: one says chapters are disappearing, the other says this
    job is becoming a burden on the database that serves readers. Sharing a
    signal would mean either could hide the other behind the send cooldown.

    Two slow passes running rather than one, and here that rule earns its keep
    twice over: the first pass after a container start reads cold, so the cold
    start is tolerated by construction instead of by a number chosen to be
    loose enough for it.
    """
    previous = await canary_store.read(db, ORPHAN_SLOW_SIGNAL)
    was_slow = previous is not None and bool(previous.streak)
    slow = elapsed >= ORPHAN_QUERY_SLOW_SECONDS
    streak = (previous.streak if previous is not None else 0) + 1 if slow else 0

    await canary_store.write(
        db,
        ORPHAN_SLOW_SIGNAL,
        observed={"seconds": round(elapsed, 3), "measured_at": _now().isoformat()},
        streak=streak,
    )
    await db.commit()

    if not slow:
        if was_slow:
            logger.info("The orphan measurement is back under its threshold")
        return

    logger.warning("The orphan measurement took %.1f seconds", elapsed)
    if streak < PASSES_BEFORE_ALERTING:
        return
    # No duration in the text, for the reason the streak is kept out of the
    # other one: it would differ every pass and the cooldown could never
    # suppress it.
    await telegram.send_alert(
        f"canary.{ORPHAN_SLOW_SIGNAL}",
        "the retired-chapter measurement is running long against source_releases",
    )


async def _judge_orphans(
    db: AsyncSession, measured: dict[str, dict[str, int]], cutoff: datetime
) -> None:
    previous = await canary_store.read(db, ORPHAN_SIGNAL)
    remembered = previous.observed if previous is not None else None
    # Copied out, and the copy is load-bearing twice over.
    #
    # `canary_store.write` looks this row up on this session and hands back the
    # very object read here, so `previous` after the write is the pass judging
    # itself.
    #
    # And what goes back must be a dict this function built, not the one it was
    # given. The JSON column is not a MutableDict: assign the same object,
    # mutated in place, and SQLAlchemy has nothing to compare, emits no UPDATE,
    # and leaves the new baselines living in this process while the database
    # keeps the old ones -- correct until the next restart and wrong after it.
    # The dict literal below is what makes that impossible, and these copies are
    # what keep it from being undone by a later edit that reaches for
    # `remembered` directly.
    baselines = dict((remembered or {}).get("baselines") or {})
    streaks = dict((remembered or {}).get("streaks") or {})

    settled = {key: counts["settled"] for key, counts in measured.items()}
    young = {key: counts["young"] for key, counts in measured.items()}
    # A source with nothing retired returns no row at all. Filling it back in
    # from what we remember is what stops a source dropping out of the result,
    # returning later with one orphan, and reading as a rise from nothing --
    # a rise the map invented by forgetting.
    for key in baselines:
        settled.setdefault(key, 0)

    above: list[str] = []
    recovered: list[str] = []
    adopted: list[str] = []
    for key in sorted(settled):
        count = settled[key]
        baseline = baselines.get(key)
        if baseline is None:
            # Never measured before. Adopted in silence: a canary with nothing
            # to compare against must not read an empty table as a change.
            baselines[key] = count
            streaks[key] = 0
            continue
        if count <= baseline:
            if streaks.get(key):
                recovered.append(key)
            # Good news is adopted at once rather than averaged in, so a
            # genuine recovery lowers the guard on the pass that sees it.
            baselines[key] = count
            streaks[key] = 0
            continue
        streak = streaks.get(key, 0) + 1
        if streak >= ORPHAN_ADOPT_AFTER_PASSES:
            adopted.append(key)
            baselines[key] = count
            streaks[key] = 0
            continue
        streaks[key] = streak
        if streak >= PASSES_BEFORE_ALERTING:
            above.append(key)

    await canary_store.write(
        db,
        ORPHAN_SIGNAL,
        observed={
            "baselines": baselines,
            "streaks": streaks,
            "settled": settled,
            "young": young,
            "measured_at": _now().isoformat(),
        },
        # The row's own column carries the longest run among the sources, so
        # that the table reads at a glance as "how long has this been going
        # on"; the per-source counts that decide anything are in `observed`,
        # because one source being in trouble for an hour and another for one
        # pass are not the same condition and must not share a number.
        streak=max(streaks.values(), default=0),
    )
    # Committed before anything is sent, so that an unreachable Telegram cannot
    # cost the counts the next pass judges by.
    await db.commit()

    for key in recovered:
        logger.info("%s: retired chapters are back to the accepted level", key)
    for key in adopted:
        logger.warning(
            "%s: the retired-chapter baseline was raised to %s after %s passes "
            "without anyone saying why",
            key, baselines[key], ORPHAN_ADOPT_AFTER_PASSES,
        )

    if not above:
        return
    await telegram.send_alert(
        f"canary.{ORPHAN_SIGNAL}",
        "retired chapters above the accepted level at: " + ", ".join(above),
    )
    # After, and not before. The diagnostic is the nice-to-have and the alert
    # is the job; nothing this query does may stand between the fault and the
    # person who needs to hear about it.
    await _log_examples(db, above, cutoff)


async def _log_examples(db: AsyncSession, sources: list[str], cutoff: datetime) -> None:
    """Twenty chapters to go and look at, in the log where they can be read.

    The alert itself cannot carry them. Its text has to be byte-identical from
    one pass to the next or `send_alert` stops recognising the fault as one it
    has already reported, and a list of example chapters is exactly the kind of
    thing that shifts every fifteen minutes. So the message says where, and the
    log -- which has no such constraint -- says which.

    Bounded twice over -- twenty rows, and the same statement timeout the
    measurement runs under -- and it only runs at all on a pass that decided
    something was wrong, so the ordinary fifteen-minute cost of this job is
    still one query.

    It is also the only part of the job that may fail without consequence, and
    it is arranged so that it can: the message has already gone out by the time
    this is called, and it swallows its own failure on top of that. A
    diagnostic that costs the alert it was meant to explain has the priorities
    backwards.
    """
    try:
        for statement in ORPHAN_QUERY_PRELUDE.get(db.bind.dialect.name, ()):
            await db.execute(text(statement))

        available = aliased(SourceRelease)
        sibling = select(1).where(
            available.logical_chapter_id == SourceRelease.logical_chapter_id,
            available.language == SourceRelease.language,
            available.is_available,
        )
        rows = await db.execute(
            select(
                SourceRelease.source_key,
                LogicalChapter.title_id,
                LogicalChapter.chapter_number,
                SourceRelease.language,
            )
            .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
            .where(
                ~SourceRelease.is_available,
                ~sibling.exists(),
                SourceRelease.source_key.in_(sources),
                SourceRelease.updated_at <= cutoff,
            )
            # Newest first: whatever went wrong went wrong recently, and the
            # rows nearest the cutoff are the ones a rollout would have made.
            .order_by(SourceRelease.updated_at.desc())
            .limit(ORPHAN_EXAMPLE_LIMIT)
        )
        examples = [
            f"{source_key} title={title_id} ch={chapter_number} [{language}]"
            for source_key, title_id, chapter_number, language in rows
        ]
        await db.rollback()
    except Exception:
        logger.exception("The retired-chapter examples could not be collected")
        try:
            await db.rollback()
        except Exception:
            logger.exception("The session could not be cleared after the diagnostic")
        return

    if not examples:
        # The rows moved between the measurement and this query, which is a
        # thing that happens and not a fault: the alert still stands on what
        # was measured.
        return
    logger.error(
        "Retired chapters with nowhere else to read them (%s of them shown): %s",
        len(examples), "; ".join(examples),
    )
