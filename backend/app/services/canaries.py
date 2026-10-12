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

With one exception, argued where it is made: the memory signal keeps its
comparison in this process rather than in the database, because a restart
destroys the thing it is measuring instead of merely interrupting it.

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
# The runbook (docs/deploy.html §09) names both of the conditions below, and
# names both of them with "two passes in a row" -- for a reason worth keeping.
# A source that times out once is a source having a bad minute, and the pass
# twenty minutes later says so by not mentioning it. Alerting on the first
# occurrence would turn the alert chat into a log of every awkward minute
# every source has, which is the same as turning it off.
PASSES_BEFORE_ALERTING = 2

# Which line of a pass's report means something is wrong, and what to call it.
#
# Only two passes are listed, and the catalogue passes are deliberately absent
# although they report `sources_failed` too. A catalogue source that cannot be
# read delays the discovery of titles nobody has asked for yet; a feed source
# that cannot be read means chapters are not arriving, and a swept source that
# was dropped means its markup has changed under us. Those two are what the
# runbook calls grounds for putting the previous image back, so those two are
# what is worth a message at three in the morning.
COMPLAINTS = {
    "source_feed_sync": ("sources_failed", "could not be read"),
    # Kept readable for historical snapshots and older deployments during a
    # rolling update. New schedulers write one of the four group ids below.
    "source_chapter_sweep": ("sources_dropped", "was dropped after repeated failures"),
    "source_chapter_sweep_mangabuff": ("sources_dropped", "was dropped after repeated failures"),
    "source_chapter_sweep_mangapoisk": ("sources_dropped", "was dropped after repeated failures"),
    "source_chapter_sweep_remanga": ("sources_dropped", "was dropped after repeated failures"),
    "source_chapter_sweep_other": ("sources_dropped", "was dropped after repeated failures"),
    "source_chapter_sweep_mangadex": ("sources_dropped", "was dropped after repeated failures"),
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
# very same row flips back -- the longest such gap measured on this catalogue
# was twenty minutes, which docs/deploy.html §09 records. In between there is
# genuinely no available sibling, and a re-upload is indistinguishable from a
# loss except by waiting.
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


async def measure_orphans(db: AsyncSession, cutoff: datetime) -> dict[str, dict[str, int]]:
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
    schedule beside the passes that do the actual work, and a watch that can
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
        measured = await measure_orphans(db, cutoff)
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


# -- How much memory this process is holding ------------------------------
#
# The sixth rollback criterion, and the last one a person was still watching
# by hand with `docker stats` in a terminal.
#
# What makes this signal harder than the other five is that this process has
# two sizes, not one, and both are correct. Measured on the live container:
# quiet, it holds about 112 MiB of anonymous memory across 7 threads; driven
# to the end of its blocking pool -- 64 chapters read at once spread over all
# sixteen registered sources, while the ordinary scheduled passes ran -- it
# holds 772 MiB across 54 threads, and it stays there. Threads do not expire
# and glibc frees to its per-thread arenas rather than to the kernel, so the
# climb is a ratchet, not a spike; four samples fifteen seconds apart read
# exactly 772 MiB, and a sampler minutes later still did.
#
# So the gap between a quiet process and a legitimately saturated one is some
# 660 MiB, which is larger than any leak worth alerting on. No single number
# added to a quiet floor can separate the two: pick one small enough to catch
# a leak and ordinary reading trips it, pick one large enough for ordinary
# reading and it tolerates a leak bigger than the process. The limit below is
# therefore in two parts -- an allowance for the threads this process has
# actually taken, and a separate absolute allowance for everything else --
# and the reason each is shaped the way it is sits with its constant.
#
# This is the one signal here that keeps nothing in `canary_snapshots`, and
# the deviation is deliberate. Every other signal compares against what was
# true before a restart, because a restart is exactly when things start going
# wrong. This one inverts that: a restart destroys the thing being measured.
# Carry a floor across one and the new process -- cold, a third of its working
# set, still importing -- reads below the remembered floor, adopts that cold
# number, then climbs to the size it was always going to be, and the climb
# reads as a leak. It would alert on every deploy. So the floor lives in this
# process, for as long as this process does, and a restart starts the
# judgement over. `telegram._alerts_said` is kept in memory for the same
# reason and says so in the same words: a restart is itself news.
#
# Two consequences fall out, both wanted. There is no row to write, so this
# job needs no Redis lock and no database session -- which means it can still
# report while Redis and PostgreSQL are the things in trouble. And if this
# ever runs in more than one container, each one judges its own memory in its
# own process, which is the only reading of "how much memory is this using"
# that means anything.
#
# The cost is that nothing about this signal can be read out of the database.
# The log line below is the whole diagnostic surface, which is why it is
# written on every pass and not only on the bad ones.

# Where the reading comes from, as a module constant so that the tests can
# point it somewhere else.
#
# Read as a global inside the function rather than bound as a default
# argument, because a default binds at import and would make the constant
# unpatchable -- which is the whole reason it is a constant.
RSS_STATUS_PATH = "/proc/self/status"

# How long after this process started before its size is evidence.
#
# The first minutes of a boot are not a measurement of anything: `init_db`
# runs, the connection pools fill, imports are still landing. But the hour is
# not sized by that -- measured cold, this process reaches its idle plateau at
# +4 minutes, sixteen times inside this window, so any value above about ten
# minutes would do for the boot itself.
#
# What the hour actually buys is a window wide enough that the floor is
# probably taken at a moment of real quiet rather than mid-ramp. That is a
# probability and not a guarantee, and the failure it does not cover is worth
# naming: a process that starts during a busy hour and never sees a quiet one
# takes its floor high, along with the thread count it was taken at. That is
# the safe direction -- see the pairing argument on `_floor_threads` -- but it
# is a weaker signal, not an equivalent one.
#
# Until this has elapsed, a reading is logged and judged against the hard
# limit alone, and no floor is taken from it.
RSS_WARMUP = timedelta(minutes=60)

# How much more than this process is accounted for is a fault rather than
# weather.
#
# An absolute delta and not a ratio, because a leak is an absolute quantity of
# leaked bytes -- it does not get larger because the process was larger to
# begin with. A ratio would also need a second constant to stop 1.5x of a
# small process being a rounding error, and that second constant is the one
# that would rot.
#
# Say plainly what this constant is not for, because the measurements above
# were first read as an argument to raise it and that reading is wrong. The
# 660 MiB a saturated pool holds is not weather and not a leak: it is a cost
# this deployment's configuration buys deliberately, and it is paid for by
# `RSS_THREAD_COST` below. Folding it in here -- 256 MiB, 512 MiB, any of the
# numbers that were proposed -- pays for a known baseline out of the leak
# allowance, and ends either alerting on ordinary reading or tolerating a leak
# larger than the whole process. Separating the two terms is what lets this
# one stay small, and 192 MiB is small on purpose.
#
# It also absorbs what the thread term cannot. The ramp is not a clean line:
# the step from 26 to 27 threads cost 215 MiB on its own, a bulk allocation
# retained the way everything here is retained, and the last thread cost 124.
# Across every measured point the reading stays between 192 and 252 MiB under
# the limit, so that is the size of leak this tolerates anywhere on the curve
# -- not the 680 MiB a single-constant design would have had to allow.
#
# The 660 MiB above is now history: `core/allocator.py` stops the allocator
# behaviour that produced it. This constant is the one of the three least
# disturbed by that, because the argument for separating the two terms holds
# whatever the baseline is -- but the ramp it was fitted to is gone, so the
# "between 192 and 252 MiB under the limit" figure is about a curve this
# process no longer draws. See `RSS_THREAD_COST` below.
RSS_GROWTH_LIMIT = 192 * 1024 * 1024

# What one more thread is allowed to cost before it is a leak.
#
# A glibc arena, which is a thing with a name and a mechanism rather than a
# fitted coefficient: freed memory goes back to the allocating thread's arena
# and not to the kernel, so each thread this process takes ratchets its
# anonymous footprint up by roughly an arena's worth and never gives it back.
# The blocking pool is 48 workers (`BLOCKING_THREAD_POOL_SIZE`), so this term
# is the difference between a canary that understands its own deployment and
# one that alerts every time the pool fills.
#
# Sixteen and not the 14.04 MiB/thread the full ramp actually measured, and
# the margin is the point. The measured slope is the slope of one ramp taken
# from one floor; this constant has to survive a floor taken at an
# unrepresentative moment. The case that decides it is a floor taken mid-ramp
# -- 164 MiB at 24 threads, which a process that never sees a quiet hour
# would take. At 16 that floor permits 836 MiB at full saturation against the
# 772 observed, and stays quiet. At 14 it permits 776 against 772, and the
# next ordinary burst is an alert.
#
# Multiplied by threads taken *since* the floor, so that at the floor itself
# the limit is exactly `_floor + RSS_GROWTH_LIMIT` and this constant changes
# nothing about the quiet case. Affine and not a ratio: `RssAnon / Threads` is
# 16.0 quiet, 6.8 at 24 threads and 14.3 at 54, because a fixed interpreter
# baseline divided by 7 idle threads makes idleness look like the worst case.
# A ratio is this model with the baseline forced to zero, and the baseline is
# the larger term.
#
# Read this before believing anything above. The mechanism the first paragraph
# describes is the one `core/allocator.py` now stops: a freed page image goes
# back to the kernel, so a worker no longer ratchets the footprint up by an
# image's worth and keeps it. Sixteen MiB a thread is the cost of an allocator
# this process has stopped running, which makes this term far too generous --
# a full pool now buys about 750 MiB of allowance for a process that should
# not need it, so the limit clamps at `RSS_HARD_LIMIT` and that clamp is the
# only live judgement left on a saturated container.
#
# It is deliberately left wrong rather than guessed at. The number is the
# slope of a ramp measured on production under a known load, and the only
# honest replacement is the same ramp measured again; a dev container walking
# a handful of titles allocates a different size distribution and would be
# measuring something else. `docs/tech-debt.md` carries the procedure, and it
# is not safe to tighten this constant before running it -- see the adoption
# branch in `_check_process_memory`, which answers a constant set too strict
# by alerting once and then adopting the saturated reading for good.
RSS_THREAD_COST = 16 * 1024 * 1024

# The level that is wrong whatever anything else says, and the only judgement
# made during the warm-up.
#
# It has two jobs. The first is the case the warm-up would otherwise hide: a
# process leaking fast enough to die before it ever settles, restarting, and
# leaking again. Without this, a crash loop every forty minutes is never
# judged at all.
#
# The second is new, and it is what makes `RSS_THREAD_COST` safe to add at
# all. A term that grows with threads is a term a thread leak can buy
# tolerance with, so it needs a ceiling: this is the most that any thread
# count may ever excuse. From a quiet floor the thread term reaches this at
# about 52 threads, which is the right handover point -- it is where the
# allowance has accounted for the whole configured pool and anything past it
# is not explained by threads any more. Raise `BLOCKING_THREAD_POOL_SIZE` and
# that handover moves; the two constants are coupled, and this is the comment
# that should be read before either moves.
#
# One GiB, which is deliberately below the worst case the image path can
# construct -- 32 concurrent images at `MAX_IMAGE_BYTES` of 20 MiB, doubled
# while `fetch_public` copies its `bytearray` into `bytes`, is about 1.28 GiB.
# If that burst ever actually happens, it is a thing the operator wants to
# hear about rather than a level to be tolerated. Note that it is only 1.33x
# the 772 MiB a saturated pool legitimately holds, which is a far thinner
# margin than it looks like it should be, and the reason is the pool and not
# this constant. There is no cgroup limit behind it to make it true, so
# raising it would buy nothing but a wider window to leak inside.
#
# It is not adoptable. A floor that has climbed far enough to make the hard
# limit unreachable is a dead end on purpose, and wants a person to look at
# this constant rather than a canary that quietly agreed with the leak.
#
# Unchanged by `core/allocator.py`, and doing more work than it was meant to
# because of it. The handover at about 52 threads was a property of
# `RSS_THREAD_COST`, which is now too large, so the clamp arrives earlier and
# this is what judges a busy container rather than a backstop behind something
# finer. That is the right way round for a term that is loose -- it is why the
# threshold freeze could land before the re-measurement -- but it is not the
# design, and it stops being true the moment that constant is re-derived.
RSS_HARD_LIMIT = 1024 * 1024 * 1024

# When a level nobody has explained becomes the level we live with. Eight
# passes is two hours at this job's interval -- the same bargain, for the same
# reason, as `ORPHAN_ADOPT_AFTER_PASSES`.
RSS_ADOPT_AFTER_PASSES = 8

RSS_SIGNAL = "process.rss"

# No numbers, for the reason none of the others carry any: `send_alert` knows
# it has already reported a condition by the text being identical, and this
# reading is different on every single pass by construction. A count of
# sources can at least repeat; a byte count never will.
RSS_ALERT_TEXT = (
    "the backend process is using more memory than this deployment has been "
    "seen to need"
)

# The judgement, for the life of this process and no longer. The floor and
# the thread count it was taken at are one fact in two variables and must be
# written together -- see the pairing argument where the floor is taken.
_floor: int | None = None
_floor_threads: int | None = None
_peak_threads = 0
_streak = 0
_started = time.monotonic()


def forget_readings() -> None:
    """Start the judgement over, as a restart would.

    Named for `telegram.forget_alerts`, and needed for the same reason: this
    is module state, so without it one test leaks its floor into the next.
    """
    global _floor, _floor_threads, _peak_threads, _streak, _started
    _floor = None
    _floor_threads = None
    _peak_threads = 0
    _streak = 0
    _started = time.monotonic()


def _status_fields() -> dict[str, int]:
    """The numeric lines of `/proc/self/status`, or nothing at all.

    One empty answer for three causes -- the file is not there, it cannot be
    read, or it has no line we understand -- and that is the point. The
    alternative shape, a branch on whether this is Linux, would be a code path
    that production never takes and the suite therefore never exercises;
    pointing `RSS_STATUS_PATH` at a written file tests all three on any
    platform, the same trick `ORPHAN_QUERY_PRELUDE` plays with dialects.

    Values are returned as `/proc` writes them: kB for the memory fields, a
    plain count for `Threads`.
    """
    try:
        with open(RSS_STATUS_PATH, "r", encoding="ascii", errors="replace") as handle:
            # Bounded, because this is an unconditional read of a file named
            # by a constant, and a constant can be repointed.
            raw = handle.read(65536)
    except OSError:
        return {}

    fields: dict[str, int] = {}
    for line in raw.splitlines():
        name, separator, rest = line.partition(":")
        if not separator:
            continue
        head = rest.strip().split(" ")[0]
        try:
            fields[name.strip()] = int(head)
        except ValueError:
            # `Name: python3.12` and friends. Not an error -- most of this
            # file is not numbers.
            continue
    return fields


def _mib(value: int | None) -> str:
    return "unknown" if value is None else f"{value // (1024 * 1024)} MiB"


async def check_process_memory() -> None:
    """Look at how much memory this process is holding, and judge it.

    Takes no session, and that is the decision rather than an omission: see
    the note above. Never raises, for the reason `record_pass` does not.
    """
    try:
        await _check_process_memory()
    except Exception:
        logger.exception("The memory canary could not be recorded")


async def _check_process_memory() -> None:
    global _floor, _floor_threads, _peak_threads, _streak

    fields = _status_fields()
    anon = fields.get("RssAnon")
    if anon is None:
        # WARNING, every pass, on purpose. In this deployment the file is
        # always there and always has this line -- it was read off the live
        # container to write these constants -- so if this line ever appears
        # in production, the line is itself the news. Letting the blanket
        # `except` above catch it instead would print a traceback every
        # fifteen minutes and read as a bug in this module.
        logger.warning(
            "No RssAnon in %s, so the memory canary is watching nothing",
            RSS_STATUS_PATH,
        )
        return

    # `RssAnon` and not `VmRSS`, and this is the substance of the signal.
    #
    # Everything in this process that can leak is anonymous: Python objects,
    # asyncpg buffers, thread stacks, the image bytes on their way through.
    # `VmRSS` adds `RssFile` on top -- the interpreter, libc, the Pillow
    # shared objects, any mapped file -- which moves with page-cache pressure
    # from work that has nothing to do with this process. That is measurable
    # rather than theoretical: over twelve quiet minutes on the live container
    # `RssAnon` held at exactly 99.1 MiB while `VmRSS` wandered from 129.3
    # down to 123.1, six MiB of movement in the term that cannot leak. That
    # file term is also the whole of the disagreement between `VmRSS` and what
    # `docker stats` prints, since Docker subtracts the inactive file pages
    # and `/proc` does not. Judging `VmRSS` means judging the leak plus a
    # number that drifts on its own.
    #
    # The cgroup figure was the other candidate and is worse here for a
    # reason particular to this application: uploads are written through the
    # page cache, up to `MAX_UPLOAD_ARCHIVE_BYTES` at a time, so one team
    # uploading a chapter moves `memory.current` by hundreds of reclaimable
    # MiB that have nothing to do with anything.
    reading = anon * 1024
    resident = fields.get("VmRSS", 0) * 1024
    # Recorded, never judged. It only goes up, so a single burst would pin it
    # for the life of the process and this signal could fire exactly once.
    # What it is worth is the sampling blind spot: it says whether a spike
    # happened between two of these passes, which nothing else here can.
    peak = fields.get("VmHWM", 0) * 1024
    # This one is judged, and it is the change measurement 5 forced. Threads
    # were written down here as a curiosity on the theory that memory tracked
    # traffic; it does not. The identical 376-page round that cost 54 MiB on a
    # cold process cost 1 MiB on a warm one, because what had changed in
    # between was the thread high-water mark and not the reading. At an arena
    # apiece, threads are the dominant term in this process's footprint -- 660
    # of the 772 MiB it holds saturated -- so a signal that recorded them and
    # judged only the total was judging the sum of a leak and a number it
    # could have explained.
    #
    # A thread *leak* remains a separate failure mode wanting its own floor
    # and its own argument. What is used here is a thread *count*, as an input
    # to explaining this reading, and `RSS_HARD_LIMIT` is what stops a runaway
    # count explaining an unbounded amount of it.
    threads = fields.get("Threads", 0)
    # The high-water mark and not the count now running, because the memory is
    # retained on the mark: arenas belong to threads that have existed, not to
    # threads that are busy. This also disarms the failure the instantaneous
    # count would have: anyio's limiter is unused today, but one `def`
    # endpoint or `StaticFiles` mount revives it, and its workers *do* expire
    # on idle -- threads would fall while the reading stayed up, and a model
    # reading the current count would call that a leak on the quietest pass of
    # the day.
    _peak_threads = max(_peak_threads, threads)

    settled = time.monotonic() - _started >= RSS_WARMUP.total_seconds()
    # The floor is the least this process has been seen holding since it
    # settled. It follows a reading down at once -- good news is adopted on
    # the pass that sees it, as it is for retired chapters -- and it only ever
    # moves up through the adoption below.
    #
    # The thread count is taken with it, and the two are only ever written
    # together, because the allowance below is counted from the floor and a
    # floor paired with someone else's thread count would count some threads
    # twice or not at all. Taking them together is sound here because both
    # series only rise: the least reading and the least thread count occur at
    # the same moment. And it fails safe -- a floor taken high, by a process
    # that never saw a quiet hour, carries the high thread count with it, so
    # the allowance is counted from further along and the guard is tighter.
    # It says "I never saw this process quiet", which is the truth.
    if settled and (_floor is None or reading < _floor):
        _floor = reading
        _floor_threads = threads
    if _floor is None or _floor_threads is None:
        allowance = 0
        limit = RSS_HARD_LIMIT
    else:
        allowance = RSS_THREAD_COST * max(0, _peak_threads - _floor_threads)
        limit = min(_floor + allowance + RSS_GROWTH_LIMIT, RSS_HARD_LIMIT)

    # Every pass, including the quiet ones. There is no row for this signal,
    # so a log nobody wrote is a signal nobody can check. Both terms of the
    # limit are printed separately, because a limit given as one number leaves
    # an operator unable to tell which of the two produced it -- and "the pool
    # filled" and "something is leaking" want different people woken up.
    logger.info(
        "Memory: %s anonymous, %s resident, %s at its peak, %s threads "
        "(%s at their most); floor %s at %s threads, allowed %s for threads "
        "plus %s spare, limit %s%s",
        _mib(reading), _mib(resident), _mib(peak), threads, _peak_threads,
        _mib(_floor), "unknown" if _floor_threads is None else _floor_threads,
        _mib(allowance), _mib(RSS_GROWTH_LIMIT),
        _mib(limit), "" if settled else " (still settling)",
    )

    if reading <= limit:
        if _streak >= PASSES_BEFORE_ALERTING:
            logger.info("Memory is back inside the level this deployment needs")
        _streak = 0
        return

    _streak += 1
    if _floor is not None and reading <= RSS_HARD_LIMIT and _streak >= RSS_ADOPT_AFTER_PASSES:
        logger.warning(
            "The memory floor was raised to %s at %s threads after %s passes "
            "without anyone saying why",
            _mib(reading), _peak_threads, RSS_ADOPT_AFTER_PASSES,
        )
        # Both, always. An adopted floor that kept the old thread count would
        # go on paying for threads the new floor already includes, and the
        # allowance would silently widen by an arena for every thread taken
        # before the adoption -- the one way this model can drift without
        # anything looking wrong in the log.
        _floor = reading
        _floor_threads = _peak_threads
        _streak = 0
        return

    if _streak < PASSES_BEFORE_ALERTING:
        # Not because one high reading is a chapter being read -- measurement
        # 5 showed the first reading after a ramp is a step and not a spike,
        # and it would still be there on the second pass. Two running is the
        # same rule every other signal here uses, and what it buys is a pass
        # in which the thread term can catch up with a ramp that happened
        # between two samples.
        #
        # It is also what stands in for the up-and-down threshold this was
        # first drawn with. That one would have latched: glibc hands freed
        # memory back to its per-thread arenas rather than to the kernel, so a
        # process that has once reached a level does not come back down below
        # it without restarting. That is measured rather than assumed -- four
        # samples fifteen seconds apart after a saturating load read the same
        # 772 MiB to the megabyte, and a sampler minutes later had it drifting
        # up rather than down.
        logger.info("Memory is above its limit; one more pass like this and it is an alert")
        return

    await telegram.send_alert(f"canary.{RSS_SIGNAL}", RSS_ALERT_TEXT)
