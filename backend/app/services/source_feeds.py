"""Walk what a source has just published, and file whatever we do not know.

Distinct from `mwx_catalog` on purpose. That module walks a source's whole
catalogue, page by page behind a persistent cursor, to discover works we have
never heard of; it is about *titles*, it carries MWX in its name, and it is
long enough already. This one walks the other end of the same source -- the
handful of works it touched in the last hour -- and its job is not to decide
anything but to make sure the rest of the machinery gets asked.

It is also not `sync_service`: that module is the writer, and everything here
calls into it rather than alongside it.
"""

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.core.config import get_settings
from app.models.models import MwxCatalogCandidate, SourceRelease, SourceTitleMapping, Title
from app.services.content_rating import PUBLIC_VALUES
from app.services.content_moderation import PUBLIC as MODERATION_PUBLIC
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.base import ReleaseFeedProvider
from app.services.chapter_providers.mwx import plain
from app.services.mwx_catalog import database_text
from app.services.source_failures import blames_the_source, classify
from app.services.source_sweep import cooled, record_failure
from app.services.sync_service import SyncService


logger = logging.getLogger(__name__)

# A source that stops answering must not hold the whole pass. The catalogue
# walk allows 90 seconds for a batch of pages; one page of the newest releases
# is a far smaller request, and a source that cannot serve it in half a minute
# is not going to serve the rest of the pass either.
FEED_TIMEOUT_SECONDS = 30
# Consecutive refresh failures after which a source is left alone until the
# next pass. Matches the extra-provider job: the same reasoning, that a site
# which has failed three titles in a row is down rather than unlucky.
FAILURES_BEFORE_DROPPING_SOURCE = 3


def feed_source_keys() -> list[str]:
    """Every registered source with an updates page we are allowed to read."""
    settings = get_settings()
    return [
        key for key in chapter_provider_registry.keys()
        # Legacy providers stay registered so their saved releases remain
        # readable, but polling them duplicates traffic MWX already makes.
        if key not in settings.BACKGROUND_SYNC_EXCLUDED_KEYS
        and isinstance(chapter_provider_registry.get(key), ReleaseFeedProvider)
    ]


async def stored_releases(db, source_key: str, entries) -> set:
    """Which of the releases this page named we already hold.

    Only the available ones. A release we once stored and later marked
    unavailable -- because the source stopped listing it -- being named again
    is news: it is back, and only a refresh puts `is_available` right.
    """
    chapter_ids = [
        chapter_id for entry in entries for chapter in entry.chapters
        if (chapter_id := database_text(chapter.source_id))
    ]
    if not chapter_ids:
        return set()
    return set((await db.execute(
        select(SourceRelease.source_chapter_id).where(
            SourceRelease.source_key == source_key,
            SourceRelease.source_chapter_id.in_(chapter_ids),
            SourceRelease.is_available.is_(True),
        )
    )).scalars())


def merge_page_entries(entries) -> list:
    """One entry per work, however many times the page names it.

    A feed page is a list of chapters, not a list of works: a source that
    published three chapters of one title in the last hour puts that title on
    the page three times. Measured on mangafreak's first page: 91 cards, 87
    works.

    Classified card by card, two cards for a work we have never seen both
    reached `file_candidate`, which is an INSERT and nothing else, and the
    page's commit died on `uq_mwx_catalog_candidate`. That commit is not
    inside the try that guards a source, so the whole pass went with it --
    filing nothing, refreshing nothing, and never reaching the sources after
    the one that repeated itself.

    Merged rather than deduplicated, because the cards differ in exactly the
    field that decides whether the work is asked about. Keeping the first and
    dropping the rest would hide the newer chapter behind the older one and
    conclude the work has nothing new: a missed chapter instead of a crash,
    which is the worse of the two.

    An entry with no source id is passed through untouched. It is dropped
    further down, where every other unusable entry is dropped, rather than
    here where the subject is duplication.
    """
    ordered: list = []
    position: dict[str, int] = {}
    for entry in entries:
        source_id = database_text(entry.candidate.source_id)
        if not source_id:
            ordered.append(entry)
            continue
        index = position.get(source_id)
        if index is None:
            position[source_id] = len(ordered)
            ordered.append(entry)
        else:
            held = ordered[index]
            ordered[index] = replace(held, chapters=held.chapters + entry.chapters)
    return ordered


async def classify_page(
    db, source_key: str, entries, *, now: datetime, retry_after: timedelta,
) -> tuple[list, list, list, list]:
    """Split one page of a feed into file it, ask about it, or leave it alone.

    A few queries for the whole page rather than a few per entry: a feed page
    is dominated by works we already carry, and asking the database about each
    of them separately is the cost of the pass.

    The cooldown is asked for in SQL along with everything else, which is both
    why it costs no extra round trip and why it is a column expression rather
    than a comparison up here -- see `source_sweep.cooled`.
    """
    entries = merge_page_entries(entries)
    source_ids = [
        source_id for entry in entries
        if (source_id := database_text(entry.candidate.source_id))
    ]
    if not source_ids:
        return [], [], [], []
    mappings = await db.execute(
        select(
            SourceTitleMapping.source_title_id,
            SourceTitleMapping.id,
            SourceTitleMapping.title_id,
            SourceTitleMapping.chapter_refresh_error,
            Title.content_rating,
            Title.moderation_status,
            cooled(now, retry_after).label("off_cooldown"),
        ).join(Title, Title.id == SourceTitleMapping.title_id).where(
            SourceTitleMapping.source_key == source_key,
            SourceTitleMapping.source_title_id.in_(source_ids),
        )
    )
    # Every mapping, broken ones included. A pair whose parser failed is still
    # a work we carry: leaving it out of this dict would send it down the
    # "never seen" path and file a second row for a title already mapped.
    mapped = {
        source_title_id: rest
        for source_title_id, *rest in mappings.all()
    }
    filed = set((await db.execute(
        select(MwxCatalogCandidate.source_title_id).where(
            MwxCatalogCandidate.source_key == source_key,
            MwxCatalogCandidate.source_title_id.in_(source_ids),
        )
    )).scalars())
    stored = await stored_releases(db, source_key, entries)
    known, unknown, up_to_date, cooling = [], [], [], []
    for entry in entries:
        source_id = database_text(entry.candidate.source_id)
        if not source_id:
            continue
        if source_id in mapped:
            mapping_id, title_id, refresh_error, content_rating, moderation_status, off_cooldown = mapped[source_id]
            if content_rating not in PUBLIC_VALUES or moderation_status != MODERATION_PUBLIC:
                continue
            # A structural parser failure is terminal for this exact pair and
            # is only ever cleared by hand. Retrying it every time the source
            # publishes is the hammering the stored error exists to prevent.
            if refresh_error is not None:
                continue
            # The feed named what it published, and we hold all of it. Asking
            # the source for this title's chapter list again would return the
            # list we just proved we have -- and a busy source repeats the same
            # works across passes for as long as they stay near the top.
            #
            # `entry.chapters` empty means the feed named no releases at all,
            # which is most of them: then nothing has been proved and the only
            # way to find out is to ask.
            if entry.chapters and all(
                database_text(chapter.source_id) in stored for chapter in entry.chapters
            ):
                up_to_date.append(entry)
                continue
            # Serving a cooldown one of the two passes put on it. Tested after
            # the block above on purpose: a cooling entry whose chapters we
            # provably hold belongs in `up_to_date`, and counting it here
            # instead would flatter the cooldown in the very report used to
            # judge whether it is working.
            #
            # Deliberately not folded together with the `refresh_error` exit,
            # however adjacent the two `continue`s look: that one is terminal
            # until a human clears it, this one expires by itself.
            if not off_cooldown:
                cooling.append(entry)
                continue
            known.append((mapping_id, title_id, entry))
        elif source_id not in filed:
            unknown.append(entry)
    return known, unknown, up_to_date, cooling


def file_candidate(db, source_key: str, entry) -> bool:
    """Record a work the feed named and we have never seen. Insert only.

    Never an UPDATE of a row that already exists, in any state. `updated_at`
    carries `onupdate`, and the ambiguity queue orders its groups by the newest
    row in each -- so merely touching a candidate reshuffles what an
    administrator is looking at, every time the feed mentions the same work.

    An existing row is left alone whatever state it is in, `unmatched`
    included. Those already carry the description the source gave, and putting
    one back to `pending` would make the enrichment pass fetch the site again
    for an answer that has not changed.
    """
    source_id = database_text(entry.candidate.source_id)
    # The same cleanup the catalogue walk applies: a name that keeps a source's
    # escape sequences is what an administrator reads in the queue.
    title = plain(database_text(entry.candidate.title) or "").strip()
    if not source_id or not title:
        return False
    db.add(MwxCatalogCandidate(
        source_key=source_key,
        source_title_id=source_id,
        catalog_title=title,
        cover_image=database_text(entry.candidate.cover_url),
    ))
    return True


async def walk_source_feeds(db, *, retry_after: timedelta, source_keys=None,
                            pages_per_source=1, max_refreshes_per_source=50,
                            now: datetime | None = None) -> dict:
    """Ask every source with an updates page what it has just published.

    `retry_after` is the caller's, not a default of this module's, because it
    is the sweep's window as well: both passes wind `chapter_refresh_failed_at`
    and a second copy of the number is how they would drift apart. Required
    rather than optional for the same reason -- the shape `sweep_sources` uses.
    """
    now = now or datetime.now(timezone.utc)
    report = {"refreshed": 0, "filed": 0, "failed": 0, "up_to_date": 0,
              "cooling": 0, "sources_failed": []}
    sync = SyncService(db)
    for source_key in (feed_source_keys() if source_keys is None else source_keys):
        provider = chapter_provider_registry.get(source_key)
        refreshes = consecutive_failures = 0
        for page in range(1, pages_per_source + 1):
            try:
                entries = await asyncio.wait_for(
                    provider.latest_releases(page=page), timeout=FEED_TIMEOUT_SECONDS
                )
            except Exception as exc:
                # Including the bridge answering 404 to a route it does not
                # have: a source that cannot be read is a failure to report,
                # not a source that published nothing.
                await db.rollback()
                report["sources_failed"].append({"source": source_key, "error": str(exc)})
                break
            if not entries:
                break
            known, unknown, up_to_date, cooling = await classify_page(
                db, source_key, entries, now=now, retry_after=retry_after,
            )
            report["up_to_date"] += len(up_to_date)
            report["cooling"] += len(cooling)
            for entry in unknown:
                if file_candidate(db, source_key, entry):
                    report["filed"] += 1
            await db.commit()
            for mapping_id, title_id, entry in known:
                if refreshes >= max_refreshes_per_source:
                    break
                if consecutive_failures >= FAILURES_BEFORE_DROPPING_SOURCE:
                    break
                try:
                    await sync.sync_title_chapters(title_id, source_key)
                except Exception as exc:
                    await db.rollback()
                    report["failed"] += 1
                    consecutive_failures += 1
                    # Without this the feed asked the same doomed title again
                    # every pass, for as long as the source kept naming it --
                    # and the sweep, which does stamp, never reached it
                    # because the feed had already spent the budget.
                    #
                    # The house rule from `source_failures`: only a verdict
                    # that provably blames the site skips the cooldown.
                    # Anything else, an unrecognised exception included, is
                    # held against the mapping, because an unstamped row is
                    # drawn first again next pass and every pass after it.
                    if not blames_the_source(classify(exc)):
                        await record_failure(db, mapping_id, now=now)
                    # One unreadable title must not cost the source its pass,
                    # and one unreachable source must not cost the others.
                    logger.warning(
                        "Feed refresh failed for title_id=%s source=%s",
                        title_id, source_key, exc_info=True,
                    )
                else:
                    refreshes += 1
                    consecutive_failures = 0
                    report["refreshed"] += 1
            if not unknown and not known:
                # Every work on this page was one we have already filed and
                # decided about, or one whose releases we already hold. Deeper
                # pages are older still, so there is nothing further back that
                # this pass would act on.
                break
    return report
