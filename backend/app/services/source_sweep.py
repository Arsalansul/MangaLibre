"""Ask every source about the titles its feed will never mention.

`source_feeds` walks the hot head of a site -- what it published in the last
hour -- and only two providers have such a page at all: nyora and MangaDex.
All eighteen MWX sources have none, so for them this module is not a backstop
but the only background chapter refresh there is. Before it, an MWX mapping
was refreshed when a reader opened the title page (`catalog.py`) and at no
other time: a work nobody had opened had not been looked at since its import.

The unit is the mapping, not the title, because "when did this source last
answer about this work" is the only question a sweep can order by, and it is
one row: `SourceTitleMapping.chapters_refreshed_at`, wound by every path that
asks -- a page view, the feed walker, this, an operator. So a work the feed
refreshed a minute ago sends itself to the tail of this queue, and no part of
this module needs to know the feed exists.

Nothing here fetches a page image or asks for chapter pages. It calls
`sync_title_chapters` and nothing else.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.core.config import get_settings
from app.models.models import SourceTitleMapping, Title
from app.services.content_rating import PUBLIC_VALUES
from app.services.source_failures import (
    SourceFailure, blames_the_source, classify,
)
from app.services.chapter_providers import chapter_provider_registry

logger = logging.getLogger(__name__)

# Sources whose mappings answer out of our own database. Sweeping `local`
# would have `LocalChapterProvider` read our rows and write them back
# unchanged; `mangadex` is swept, because its feed sees new chapters but
# nothing else puts `is_available` right on a title nobody opens.
NEVER_SWEPT = frozenset({"local"})


async def sweepable_source_keys(db) -> list[str]:
    """The sources we both have mappings for and can still talk to.

    Taken from the mappings rather than from the registry, because a source
    with no mappings has nothing to sweep, and intersected with the registry,
    because a mapping to a provider this build dropped is a row nothing can
    answer for. `catalog.py` has to catch that case with a guard; here it
    simply never enters the queue.

    The intersection is a membership test and not a `get`, because `get` is
    the wrong question to ask about a key that may not be there: it raises
    rather than answering. `feed_source_keys` and `discover_mwx_catalog` walk
    `keys()` for the same reason.
    """
    settings = get_settings()
    registered = set(chapter_provider_registry.keys())
    stored = (await db.scalars(
        select(SourceTitleMapping.source_key).distinct()
    )).all()
    return sorted(
        key for key in stored
        if key not in NEVER_SWEPT
        and key not in settings.BACKGROUND_SYNC_EXCLUDED_KEYS
        and key in registered
    )


def cooled(now: datetime, retry_after: timedelta):
    """Mappings not currently serving a cooldown, as a SQL predicate.

    A predicate rather than a comparison in Python because the column is
    `DateTime(timezone=True)` and SQLite hands it back naive: comparing that
    to an aware `now` raises `TypeError` instead of answering, and the tests
    run on SQLite. In SQL both behave.

    Shared with `source_feeds`, which winds the same column with the same
    window. Both passes have to agree on what the column means -- two windows
    on one timestamp would make it mean whichever pass wrote last, and a pass
    stamping on the shorter one would silently void the other's cooldown.
    """
    return (
        (SourceTitleMapping.chapter_refresh_failed_at.is_(None))
        | (SourceTitleMapping.chapter_refresh_failed_at < now - retry_after)
    )


async def due_mappings(db, source_key: str, *, limit: int, min_age: timedelta,
                       retry_after: timedelta, now=None) -> list[tuple[int, int]]:
    """The next `limit` (id, title_id) pairs this source owes us an answer on.

    Two stages rather than one `NULLS FIRST` ordering, so that the policy is
    legible and so that each has its own index:

      never asked about -- oldest mapping first, which is import order
      asked about longest ago -- strict FIFO on the answer

    Strict FIFO is what stops a dormant finished work from starving. It is a
    round: nothing can overtake anything twice, so every mapping reaches the
    head exactly once per cycle however little it changes. Ordering by when a
    work last *changed* -- which is what the job this replaces did -- inverts
    that, because a completed work never changes and therefore stands at the
    head forever.

    Excluded either way: a mapping stopped by a parser error, which only a
    person or a rebind clears (the same condition `catalog.py` and
    `source_feeds` apply), and one that failed recently enough to still be
    cooling off.
    """
    now = now or datetime.now(timezone.utc)
    common = (
        SourceTitleMapping.source_key == source_key,
        SourceTitleMapping.chapter_refresh_error.is_(None),
        Title.content_rating.in_(PUBLIC_VALUES),
        cooled(now, retry_after),
    )
    unasked = (await db.execute(
        select(SourceTitleMapping.id, SourceTitleMapping.title_id)
        .join(Title, Title.id == SourceTitleMapping.title_id)
        .where(*common, SourceTitleMapping.chapters_refreshed_at.is_(None))
        .order_by(SourceTitleMapping.id)
        .limit(limit)
    )).all()
    if len(unasked) >= limit:
        return [tuple(row) for row in unasked]
    stale = (await db.execute(
        select(SourceTitleMapping.id, SourceTitleMapping.title_id)
        .join(Title, Title.id == SourceTitleMapping.title_id)
        .where(*common, SourceTitleMapping.chapters_refreshed_at < now - min_age)
        .order_by(SourceTitleMapping.chapters_refreshed_at)
        .limit(limit - len(unasked))
    )).all()
    return [tuple(row) for row in (*unasked, *stale)]


async def record_failure(db, mapping_id: int, now=None) -> None:
    """Note that this source did not answer, and nothing more than that.

    Deliberately not `catalog.py`'s `stop_source`, which writes
    `chapter_refresh_error` and sends a bug report. One source changing its URL
    scheme would give a single pass thousands of Telegram messages and
    thousands of permanently stopped mappings. A sweep sees a source at its
    worst -- old works, dead pages, moved slugs -- and is the last thing that
    should be allowed to pass a verdict. Declaring a mapping broken stays with
    the path a reader is on, where a person sees it.

    The cost is that a genuinely deleted page is asked again every cooldown
    forever, which is why the cooldown is a week rather than an hour.

    A statement rather than an attribute, because the caller has just rolled
    back and holds no usable ORM state.
    """
    await db.execute(
        update(SourceTitleMapping)
        .where(SourceTitleMapping.id == mapping_id)
        .values(chapter_refresh_failed_at=now or datetime.now(timezone.utc))
    )
    await db.commit()


# Consecutive failures we cannot pin on the site after which a source is left
# alone until the next tick. The same number as `source_feeds`, spelled again
# rather than imported: three titles failing in a row is a site that is down
# rather than unlucky, and the two passes are free to disagree about it later.
# Unreachable on its own, which is the point of the second threshold below:
# every source outside SWEEP_BUDGET_OVERRIDES is drawn two mappings per pass,
# and `failures` starts at zero on each one.
FAILURES_BEFORE_DROPPING_SOURCE = 3

# The same, for failures the site itself owns -- a 5xx, a refused connection.
# Two, because it has to be reachable at the default budget of two and because
# one is too few: a single bad response would then cost a thirty-budget source
# its entire tick. Asking a second title is what separates "this site is down"
# from "that one row is unlucky", and it is the smallest question that can.
OUTAGES_BEFORE_DROPPING_SOURCE = 2


async def sweep_sources(db, *, budget_per_source: int, budget_overrides=None,
                        min_age: timedelta, retry_after: timedelta,
                        source_keys=None, now=None,
                        min_source_interval_seconds: float = 0) -> dict:
    """Ask a bounded number of titles per source, taking the sources in turn.

    One queue per source, then waves drawing one mapping from each: A, B, C,
    A, B, C. So a slow site cannot occupy the tick, and two requests to the
    same site have every other site between them -- which is cheaper politeness
    than a sleep, because the time is spent working.

    Sequential, not `asyncio.gather`. `sync_title_chapters` writes and commits
    on this one session, and concurrent writers on a single `AsyncSession` is
    the MissingGreenlet that `mwx_catalog` documents at length. The real
    ceiling on a site is below this anyway: `SourceLimits.html_slots` is two
    per provider, process-wide.
    """
    report = {"refreshed": 0, "failed": 0, "sources_dropped": []}
    if source_keys is None:
        source_keys = await sweepable_source_keys(db)
    overrides = budget_overrides or {}
    queues = {}
    for source_key in source_keys:
        drawn = await due_mappings(
            db, source_key, limit=overrides.get(source_key, budget_per_source),
            min_age=min_age, retry_after=retry_after, now=now,
        )
        if drawn:
            queues[source_key] = list(drawn)
    # Imported here so the module can be read, and its selection tested,
    # without dragging in the writer and everything the writer imports.
    from app.services.sync_service import SyncService

    sync = SyncService(db)
    failures = dict.fromkeys(queues, 0)
    outages = dict.fromkeys(queues, 0)
    last_started_at: dict[str, float] = {}
    for wave in range(max((len(queue) for queue in queues.values()), default=0)):
        for source_key, queue in queues.items():
            if (
                wave >= len(queue)
                or failures[source_key] >= FAILURES_BEFORE_DROPPING_SOURCE
                or outages[source_key] >= OUTAGES_BEFORE_DROPPING_SOURCE
            ):
                continue
            if min_source_interval_seconds > 0 and source_key in last_started_at:
                elapsed = asyncio.get_running_loop().time() - last_started_at[source_key]
                if elapsed < min_source_interval_seconds:
                    await asyncio.sleep(min_source_interval_seconds - elapsed)
            last_started_at[source_key] = asyncio.get_running_loop().time()
            mapping_id, title_id = queue[wave]
            try:
                await sync.sync_title_chapters(title_id, source_key)
            except Exception as exc:
                await db.rollback()
                verdict = classify(exc)
                if verdict is SourceFailure.GONE:
                    # Drawn and then deleted. Nobody failed, so it is neither
                    # counted against the source nor held against the mapping
                    # -- which no longer exists to be held against.
                    continue
                report["failed"] += 1
                logger.warning(
                    "Sweep refresh failed for title_id=%s source=%s verdict=%s",
                    title_id, source_key, verdict and verdict.value,
                    exc_info=True,
                )
                if blames_the_source(verdict):
                    # No `record_failure`: the site refused everyone, so this
                    # mapping did nothing to earn a week out of the rotation.
                    # It is simply drawn again next pass, which costs nothing
                    # -- asking a different one of this source's titles would
                    # have failed in exactly the same way.
                    outages[source_key] += 1
                    failures[source_key] = 0
                    reached = outages[source_key], OUTAGES_BEFORE_DROPPING_SOURCE
                else:
                    failures[source_key] += 1
                    outages[source_key] = 0
                    # The stamp went back with that rollback, so this is the
                    # only record that the mapping was reached at all -- and
                    # the only thing keeping it out of the very next tick.
                    await record_failure(db, mapping_id, now=now)
                    reached = failures[source_key], FAILURES_BEFORE_DROPPING_SOURCE
                if reached[0] == reached[1]:
                    report["sources_dropped"].append(source_key)
                    logger.warning(
                        "Leaving %s alone until the next tick: %s failures in a row",
                        source_key, reached[1],
                    )
            else:
                report["refreshed"] += 1
                failures[source_key] = 0
                outages[source_key] = 0
    return report
