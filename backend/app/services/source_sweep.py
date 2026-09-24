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

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.core.config import get_settings
from app.models.models import SourceTitleMapping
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
    """
    settings = get_settings()
    stored = (await db.scalars(
        select(SourceTitleMapping.source_key).distinct()
    )).all()
    return sorted(
        key for key in stored
        if key not in NEVER_SWEPT
        and key not in settings.EXTRA_PROVIDER_SYNC_EXCLUDED_KEYS
        and chapter_provider_registry.get(key) is not None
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
    cooled = (
        (SourceTitleMapping.chapter_refresh_failed_at.is_(None))
        | (SourceTitleMapping.chapter_refresh_failed_at < now - retry_after)
    )
    common = (
        SourceTitleMapping.source_key == source_key,
        SourceTitleMapping.chapter_refresh_error.is_(None),
        cooled,
    )
    unasked = (await db.execute(
        select(SourceTitleMapping.id, SourceTitleMapping.title_id)
        .where(*common, SourceTitleMapping.chapters_refreshed_at.is_(None))
        .order_by(SourceTitleMapping.id)
        .limit(limit)
    )).all()
    if len(unasked) >= limit:
        return [tuple(row) for row in unasked]
    stale = (await db.execute(
        select(SourceTitleMapping.id, SourceTitleMapping.title_id)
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
