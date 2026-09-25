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
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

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
