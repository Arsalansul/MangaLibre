import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from apscheduler.events import (
    EVENT_JOB_ERROR, EVENT_JOB_MAX_INSTANCES, EVENT_JOB_MISSED,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.core.allocator import configure_allocator
from app.core.config import get_settings
from app.api import mwx
from app.api import catalog, chapter_refresh, collections, covers, external_accounts, feedback, friends, search, users, profile_avatar, profile_stats, library, notifications, ratings, social, reviews, admin, recommendations, mangadex, nyora, teams, uploads, wallet
from app.database.session import background_engine, background_session, engine
from app.services.chapter_providers import chapter_provider_registry
from app.services.catalog_cache import catalog_cache
from app.services.image_proxy import close_image_clients
from app.services.page_cache import page_list_cache
from app.services.personal_recommendations import personal_recommendation_service
from app.services.rate_limit import rate_limiter
from app.services import canaries, external_identity, github_issues, heartbeat, telegram
from app.services.source_redirect_reports import DELIVERY_INTERVAL_MINUTES, drain_source_redirect_reports
from app.services.transactional_email import close_email_sender
from app.services.redis_lock import redis_lock_manager
from app.services.mwx_catalog import discover_mwx_catalog, enrich_mwx_metadata
from app.services.source_feeds import walk_source_feeds
from app.services.source_sweep import sweep_sources, sweepable_source_keys
from app.services.rating_seed import seed_ratings
from app.services.home_shelves import refresh_home_shelves
from app.services.title_index import reconcile_name_keys

settings = get_settings()
logger = logging.getLogger(__name__)

# A source that has failed this many times in a row is down rather than
# unlucky, and the pass still has hundreds of mappings from other sources to
# get through. Counted per source and reset by that source's next success, so a
# single awkward title costs nothing.
MWX_CATALOG_JOB_TIMEOUT_SECONDS = 25 * 60
MWX_CATALOG_METADATA_JOB_TIMEOUT_SECONDS = 25 * 60
MWX_CATALOG_PAGES_PER_SOURCE = 10
MWX_CATALOG_INTERVAL_MINUTES = 15
MWX_CATALOG_METADATA_INTERVAL_MINUTES = 5
MWX_CATALOG_METADATA_FIRST_RUN_MINUTES = 1
# The whole point of the feed: a chapter published now is on the site within
# the hour rather than within the day the retention window allows. One page
# per source, because at this interval the second page holds what the first
# one held twenty minutes ago.
SOURCE_FEED_INTERVAL_MINUTES = 20
SOURCE_FEED_PAGES_PER_SOURCE = 1
# A ceiling on the work one pass may create, not an expectation. A source
# that published fifty titles in twenty minutes is a source whose feed we
# are reading wrong, and the rest keeps until the next pass either way.
SOURCE_FEED_REFRESHES_PER_SOURCE = 50
SOURCE_FEED_JOB_TIMEOUT_SECONDS = 10 * 60

# The sweep: what the feed cannot reach. Only MangaDex and nyora publish an
# updates page at all, so for every MWX source this is the whole of their
# background chapter refresh.
SWEEP_INTERVAL_MINUTES = 30
# Deliberately uneven, because the catalogue is. Of the mappings on sources
# that matter to a reader, 88% sit on MangaDex or nyora and are already served
# by the feed; the two that matter and have no feed are mangabuff (5205
# mappings) and mangapoisk (6033), and at this budget each is walked end to end
# in roughly four days. Measured on the live catalogue at 1.0s and 1.4s a title.
#
# The rest -- hentai2read at 57k, mangahere at 33k, mangakatana, mangatown --
# are bulk-imported aggregator catalogues nobody reads from, and they get a
# trickle. Spreading the budget evenly across all twenty-five sources is what
# made the first arithmetic give mangabuff a hundred-day cycle: the large
# sources are not the important ones.
#
# MangaDex is swept at all only because its feed sees new chapters and nothing
# else puts is_available right on a title no reader opens.
SWEEP_BUDGET_PER_SOURCE = 2
SWEEP_MANGABUFF_BUDGET = 30
SWEEP_MANGAPOISK_BUDGET = 30
SWEEP_REMANGA_BUDGET = 20
SWEEP_MANGADEX_BUDGET = 20
# ReManga exposes a cheap latest-releases feed for fresh chapters. The sweep is
# the slower safety net for old mappings: a live refresh currently takes about
# 1.5 seconds, so twenty titles add roughly half a minute to the mixed group.
# MangaBuff starts returning 429 after a burst of roughly twenty title
# refreshes. One title can require both its page and lazy chapter endpoint, so
# pace title starts rather than individual HTTP calls. Thirty titles still fit
# comfortably inside the four-minute group deadline.
SWEEP_MANGABUFF_MIN_SOURCE_INTERVAL_SECONDS = 3
SWEEP_DEDICATED_SOURCE_KEYS = frozenset({
    "mwx-mangabuff", "mwx-mangapoisk", "mwx-remanga", "mangadex",
})
# How stale an answer has to be before it is worth asking again. Also what
# keeps the sweep off a title the feed refreshed minutes ago: both wind the
# same column, so the two passes need no knowledge of each other.
SWEEP_MIN_AGE = timedelta(hours=24)
# A source that answered 404 may have lost the page or may be having a bad
# day, and a sweep is the last thing that should decide which. So it asks
# again -- once a week rather than once a cycle. Kept the name it was born
# with, but it is no longer the sweep's alone: the feed pass below obeys the
# same window, because the two wind one column and a second number here would
# mean the column said whichever pass wrote last.
SWEEP_RETRY_AFTER = timedelta(days=7)
SWEEP_JOB_TIMEOUT_SECONDS = 4 * 60
# The feed is the first chapter pass. The five sweep groups below stay away
# from its minute and from each other, so their source reads do not form one
# burst after every scheduler cycle.
SOURCE_FEED_FIRST_RUN_MINUTES = 2
# Five smaller passes instead of one large burst. Five minutes between them
# is long enough for each measured group and the four-minute deadline prevents
# an awkward source from overlapping the next group by construction.
SWEEP_MANGABUFF_FIRST_RUN_MINUTES = 10
SWEEP_MANGAPOISK_FIRST_RUN_MINUTES = 15
SWEEP_REMANGA_FIRST_RUN_MINUTES = 20
SWEEP_OTHER_FIRST_RUN_MINUTES = 25
SWEEP_MANGADEX_FIRST_RUN_MINUTES = 30

# Keeping `title_name_keys` level with the name columns. A trigger notes every
# title whose names were written and this answers for the notes; until now the
# only thing that did was `enrich_mwx_metadata`, at the head of its own pass,
# which made the freshness of the whole matching index a side effect of the
# catalogue pass finishing.
#
# The same interval as the pass that reads the keys, because the only consumer
# is `matching_titles` and the only caller of that is `enrich_mwx_metadata`:
# draining less often than it runs would guarantee it matched against keys
# older than one of its own passes.
NAME_KEY_DRAIN_INTERVAL_MINUTES = MWX_CATALOG_METADATA_INTERVAL_MINUTES
# Offset from that pass for the same reason the sweep is offset from the feed.
# Both take the same advisory lock, and there the loser does not wait -- it
# gives up its whole tick. Two minutes is enough that they never coincide.
NAME_KEY_DRAIN_FIRST_RUN_MINUTES = MWX_CATALOG_METADATA_FIRST_RUN_MINUTES + 2
# Titles per tick, not keys. 414426 keys over 166241 titles is two and a half
# each, so this is on the order of fifty thousand rows -- ten chunks, seconds.
# At this interval it is 240000 titles an hour, orders of magnitude above any
# rate the catalogue can actually be written at; in the steady state the queue
# is empty and a tick is one SELECT.
NAME_KEY_DRAIN_BUDGET = 20000
# Not sized for the drain above, which cannot approach it. Sized for the one
# tick after `NAME_KEY_VERSION` is bumped, when `init_db` has emptied the table
# and the automatic choice becomes a full rebuild of all 414426 rows. That is
# the only thing here that takes minutes, and it is why this number must not be
# "optimised" down to match the ordinary tick.
NAME_KEY_DRAIN_JOB_TIMEOUT_SECONDS = 10 * 60

# Giving a newly discovered title the rating its sources already have.
#
# `rating_seed` is the starting weight of the public rating rather than
# decoration: `rebuild_title_rating` weighs local votes against it and its
# count. An unseeded title reads 0.0 for ever until somebody votes, and until
# now the only thing that seeded one was `app/scripts/seed_ratings.py` run by
# hand -- once, across the whole catalogue, after which nothing checked
# anything again.
#
# Ten minutes, and not for urgency. Every path that creates a Title writes its
# first SourceTitleMapping in the same transaction -- `mwx_catalog`,
# `sync_service`, the explicit imports -- so this queue never holds a title
# whose sources have not arrived yet, and no interval here can be "too early".
# What the interval buys is only that a title imported by the metadata pass is
# seeded within two of its ticks.
RATING_SEED_INTERVAL_MINUTES = 10
# Titles per tick, and a politeness budget rather than a throughput target.
# Unlike the name key drain above, every title here is an HTTP request to a
# third party through the same two-slot `html_slots` semaphore that readers
# queue on. Forty titles at the importer's half-second pacing is around eighty
# seconds of one of those slots per ten minutes -- a duty cycle no reader can
# feel -- and 240 titles an hour, above the rate the catalogue passes create
# titles at in the steady state.
#
# Not sized for a backfill: 166000 titles at this rate is a month. The script
# is what a backfill is for, and it takes the lock below, so the two can never
# run at once.
RATING_SEED_BUDGET = 40
# Half the interval, the same relation the feed and the sweep have to theirs.
# Under `max_instances=1` a tick that overruns its interval is not queued but
# dropped, which is why the margin is on this side of the interval.
#
# The headroom is for one title rather than forty: `run_blocking` gives an MWX
# source sixty seconds, and a title mapped to several hanging rating sources
# can spend minutes on its own. Reaching this deadline costs nothing --
# `process_next` commits each title separately, so every title already seeded
# keeps its stamp and the next tick resumes behind it. That is the one way
# this pass is cheaper to interrupt than the sweep.
RATING_SEED_JOB_TIMEOUT_SECONDS = 5 * 60
# Nine minutes, into the gap between the heartbeat at +6 and the sweep at +12.
# At ten-minute steps this never shares a minute with the three five-minute
# passes -- 9, 19, 29 against 1/6/11 and 3/8/13 -- which is what matters,
# because the metadata pass and the drain are the ones that also ask sources.
#
# It does coincide with the memory check at :19 and :49, and that is accepted
# rather than overlooked: with three fifteen-minute passes already placed,
# no ten-minute offset avoids all of them. The memory check is the cheapest
# one to land on -- it takes no lock and opens no session, which
# `test_the_memory_check_takes_no_lock_and_opens_no_session` holds it to.
RATING_SEED_FIRST_RUN_MINUTES = 9

# The public home shelves are shared derived data. Readers use the old bounded
# query after Redis loss; this pass replaces it with a chapter-clean list away
# from request latency. It touches no provider and may safely be a few minutes
# stale.
HOME_SHELF_INTERVAL_MINUTES = 10
HOME_SHELF_FIRST_RUN_MINUTES = 8
HOME_SHELF_JOB_TIMEOUT_SECONDS = 2 * 60

# Watching for chapters that retired and were not replaced.
#
# Fifteen minutes rather than the five this was first drawn at. The feed and
# the sweep -- the only two passes that move this number -- run every twenty
# and thirty minutes, so most five-minute readings would be a copy of the one
# before it, and sampling faster than the thing you are measuring buys nothing
# but load on the database readers are using.
#
# The interval is not what tolerates a MangaDex re-upload; `ORPHAN_SETTLE`
# does, in minutes, where it can be justified by the observation it came from.
# Tuning an interval to out-run another site's upload habits would be fitting a
# schedule to a single measurement. So this is chosen on latency and cost
# alone: a genuine loss is spoken for within ninety minutes of starting, which
# is well inside the window in which anyone decides to roll back.
ORPHAN_CHECK_INTERVAL_MINUTES = 15
# Seven minutes, into a gap the others leave. They first run at +1, +2, +3, +4,
# +5 and +12, and a measurement that reads the whole releases table has no
# business starting in the same minute as a pass that is writing to it.
ORPHAN_CHECK_FIRST_RUN_MINUTES = 7

# Fifteen minutes, matching the orphan check, and for one reason only: eight
# passes has to keep meaning two hours. `RSS_ADOPT_AFTER_PASSES` is counted in
# passes, so the interval is what gives it a duration, and a second interval
# here would mean the same constant meant two different lengths of patience in
# the same module.
MEMORY_CHECK_INTERVAL_MINUTES = 15
# Four minutes, into the one gap left between +3 and +5. This job reads a file
# in /proc and compares two integers -- it takes no lock, opens no session and
# touches no network -- so the stagger buys nothing here except log lines that
# can be read without being interleaved with a pass doing real work.
MEMORY_CHECK_FIRST_RUN_MINUTES = 4

# Telling an external switch that this deployment is still alive.
#
# Five minutes because the operator sets the switch's grace period to a small
# multiple of this, so this is the resolution of "the process stopped
# entirely". Longer and every such outage is discovered that much later.
# Shorter improves nothing: for every failure except a dead process, the
# latency is dominated by `heartbeat.PASS_MAX_SILENCE` at forty-five minutes.
HEARTBEAT_INTERVAL_MINUTES = 5
# Six minutes, into the one gap left between the catalogue pass at +5 and the
# orphan check at +7. The stagger buys what it buys for the others, and the
# first ping has to land well inside any grace period a person would set.
HEARTBEAT_FIRST_RUN_MINUTES = 6

# The one message a day that is not about anything being wrong.
#
# A fixed hour rather than `interval, hours=24` from boot, for three reasons in
# ascending order of weight: an interval digest drifts a little further from
# the deploy hour with every restart and eventually arrives at four in the
# morning; a deploy near its boundary produces two digests in five minutes, or
# none for a day; and a digest that fails to arrive at a *known* hour is itself
# something a person notices, which is half of what the message is for.
#
# 06:00 UTC is 09:00 in Moscow. Stated in UTC and pinned with an explicit
# timezone on the trigger, because APScheduler's cron default is the
# scheduler's own timezone -- so a `TZ` set in compose later would silently
# move the one message whose arrival time is the signal.
DIGEST_HOUR_UTC = 6
DIGEST_MINUTE = 0


async def sync_mwx_catalog_job() -> None:
    """Discover a bounded batch of new titles from each MWX catalogue."""
    async with redis_lock_manager.lock("mwx-catalog-sync", ttl=900) as acquired:
        if not acquired:
            return
        try:
            async with asyncio.timeout(MWX_CATALOG_JOB_TIMEOUT_SECONDS):
                async with background_session() as db:
                    report = await discover_mwx_catalog(
                        db, pages_per_source=MWX_CATALOG_PAGES_PER_SOURCE
                    )
                    logger.info("MWX catalogue discovery finished: %s", report)
                    await canaries.record_pass(db, "mwx_catalog_sync", report)
        except TimeoutError:
            logger.warning(
                "MWX catalogue iteration reached its %s-second deadline; "
                "committed batches will continue on the next run",
                MWX_CATALOG_JOB_TIMEOUT_SECONDS,
            )


async def sync_mwx_catalog_metadata_job() -> None:
    """Enrich discovered MWX titles independently from catalogue discovery."""
    async with redis_lock_manager.lock("mwx-catalog-metadata", ttl=300) as acquired:
        if not acquired:
            return
        try:
            async with asyncio.timeout(MWX_CATALOG_METADATA_JOB_TIMEOUT_SECONDS):
                async with background_session() as db:
                    report = await enrich_mwx_metadata(db, budget_per_source=200)
                    logger.info("MWX catalogue metadata finished: %s", report)
                    await canaries.record_pass(db, "mwx_catalog_metadata_sync", report)
        except TimeoutError:
            # Cancelling a long asyncpg operation can leave its pooled
            # connection unusable. Drop the background pool so the next pass
            # opens a clean connection instead of failing every five minutes
            # during pool_pre_ping with MissingGreenlet.
            await background_engine.dispose()
            logger.warning(
                "MWX catalogue metadata iteration reached its %s-second deadline; "
                "committed titles will continue on the next run",
                MWX_CATALOG_METADATA_JOB_TIMEOUT_SECONDS,
            )
        except SQLAlchemyError:
            await background_engine.dispose()
            logger.exception(
                "MWX catalogue metadata database connection failed; "
                "the background pool was reset for the next run"
            )


async def sync_source_feeds_job() -> None:
    """Ask every source with an updates page what it has just published.

    The cheap half of keeping chapters current: one request per source, acting
    only on the handful of works the source itself names. `sweep_source_chapters_job`
    is the other half, for the sources that publish no such page at all.
    """
    async with redis_lock_manager.lock("source-feed-sync", ttl=300) as acquired:
        if not acquired:
            return
        try:
            async with asyncio.timeout(SOURCE_FEED_JOB_TIMEOUT_SECONDS):
                async with background_session() as db:
                    report = await walk_source_feeds(
                        db,
                        retry_after=SWEEP_RETRY_AFTER,
                        pages_per_source=SOURCE_FEED_PAGES_PER_SOURCE,
                        max_refreshes_per_source=SOURCE_FEED_REFRESHES_PER_SOURCE,
                    )
                    # The only place the shape of a pass is visible: without it
                    # a source that quietly stopped answering looks exactly like
                    # one with nothing new to report.
                    logger.info("Source feed pass finished: %s", report)
                    await canaries.record_pass(db, "source_feed_sync", report)
        except TimeoutError:
            # Cancelling a long asyncpg operation can leave its pooled
            # connection unusable, so the next pass would fail on pool_pre_ping
            # rather than on whatever was actually slow.
            await background_engine.dispose()
            logger.warning(
                "Source feed pass reached its %s-second deadline; "
                "committed work will continue on the next run",
                SOURCE_FEED_JOB_TIMEOUT_SECONDS,
            )
        except SQLAlchemyError:
            await background_engine.dispose()
            logger.exception(
                "Source feed database connection failed; "
                "the background pool was reset for the next run"
            )


async def _sweep_source_group(*, job_id: str, source_keys: frozenset[str] | None,
                              budget_per_source: int,
                              min_source_interval_seconds: float = 0) -> None:
    """Refresh one isolated slice of the chapter-source queues."""
    async with redis_lock_manager.lock(job_id.replace("_", "-"), ttl=300) as acquired:
        if not acquired:
            return
        try:
            async with asyncio.timeout(SWEEP_JOB_TIMEOUT_SECONDS):
                async with background_session() as db:
                    available = await sweepable_source_keys(db)
                    selected = [
                        key for key in available
                        if (
                            key not in SWEEP_DEDICATED_SOURCE_KEYS
                            if source_keys is None else key in source_keys
                        )
                    ]
                    report = await sweep_sources(
                        db,
                        budget_per_source=budget_per_source,
                        min_age=SWEEP_MIN_AGE,
                        retry_after=SWEEP_RETRY_AFTER,
                        source_keys=selected,
                        min_source_interval_seconds=min_source_interval_seconds,
                    )
                    logger.info("Source chapter sweep %s finished: %s", job_id, report)
                    await canaries.record_pass(db, job_id, report)
        except TimeoutError:
            await background_engine.dispose()
            logger.warning(
                "Source chapter sweep %s reached its %s-second deadline; "
                "the mappings it did reach keep their stamps",
                job_id, SWEEP_JOB_TIMEOUT_SECONDS,
            )
        except SQLAlchemyError:
            await background_engine.dispose()
            logger.exception(
                "Source chapter sweep %s database connection failed; "
                "the background pool was reset for the next run",
                job_id,
            )


async def sweep_mangabuff_chapters_job() -> None:
    await _sweep_source_group(
        job_id="source_chapter_sweep_mangabuff",
        source_keys=frozenset({"mwx-mangabuff"}),
        budget_per_source=SWEEP_MANGABUFF_BUDGET,
        min_source_interval_seconds=SWEEP_MANGABUFF_MIN_SOURCE_INTERVAL_SECONDS,
    )


async def sweep_mangapoisk_chapters_job() -> None:
    await _sweep_source_group(
        job_id="source_chapter_sweep_mangapoisk",
        source_keys=frozenset({"mwx-mangapoisk"}),
        budget_per_source=SWEEP_MANGAPOISK_BUDGET,
    )


async def sweep_other_source_chapters_job() -> None:
    await _sweep_source_group(
        job_id="source_chapter_sweep_other",
        source_keys=None,
        budget_per_source=SWEEP_BUDGET_PER_SOURCE,
    )


async def sweep_remanga_chapters_job() -> None:
    await _sweep_source_group(
        job_id="source_chapter_sweep_remanga",
        source_keys=frozenset({"mwx-remanga"}),
        budget_per_source=SWEEP_REMANGA_BUDGET,
    )


async def sweep_mangadex_chapters_job() -> None:
    await _sweep_source_group(
        job_id="source_chapter_sweep_mangadex",
        source_keys=frozenset({"mangadex"}),
        budget_per_source=SWEEP_MANGADEX_BUDGET,
    )


async def drain_name_keys_job() -> None:
    """Answer for the titles whose names were written since the last tick.

    The matching index is only as current as its last drain, and until now the
    only drain was the one at the head of `enrich_mwx_metadata`. That made the
    freshness of every name lookup in the system a side effect of a catalogue
    pass reaching its end -- and that pass now spends a small budget on the
    queue rather than all of it, precisely because this owns the rest.

    No Redis lock, unlike the three jobs above it, and the difference is
    deliberate: `reconcile_name_keys` takes an advisory lock in the database
    itself, which covers this, `enrich_mwx_metadata` and `sync_mwx_catalog` run
    by hand, in every container. A Redis lock here would be a second mechanism
    with the same meaning and two ways to disagree with the first.
    """
    try:
        async with asyncio.timeout(NAME_KEY_DRAIN_JOB_TIMEOUT_SECONDS):
            async with background_session() as db:
                written = await reconcile_name_keys(db, budget=NAME_KEY_DRAIN_BUDGET)
                if written:
                    logger.info("Name key drain wrote %s keys", written)
                await canaries.record_pass(db, "name_key_drain")
    except TimeoutError:
        await background_engine.dispose()
        logger.warning(
            "Name key drain reached its %s-second deadline; the notes it did "
            "not answer for are still queued",
            NAME_KEY_DRAIN_JOB_TIMEOUT_SECONDS,
        )
    except SQLAlchemyError:
        await background_engine.dispose()
        logger.exception(
            "Name key drain database connection failed; "
            "the background pool was reset for the next run"
        )


async def seed_title_ratings_job() -> None:
    """Give a newly discovered title the rating its sources already have.

    Locked under the same name `app/scripts/seed_ratings.py` takes, and that
    is the whole reason the lock is here. `process_next` selects `FOR UPDATE
    SKIP LOCKED`, so two runners could never work the same title, and one
    process under `max_instances=1` cannot overlap itself. What a second
    runner would double is the request rate at the sources -- and the second
    runner this deployment actually has is an operator running the backfill by
    hand. Sharing the name is what makes the two exclusive: the script raises
    SystemExit when it cannot take it, and this stands down.

    The one departure from the passes above is the canary on a tick that stood
    down. A backfill holds that lock for the better part of a day, and a pass
    that wrote no row for that long would have `heartbeat.check` withhold the
    ping and page the operator for work the operator started. `record_pass`
    means "this job reached its end", and a tick that yielded to the script
    did.
    """
    async with redis_lock_manager.lock("rating-seed-import", ttl=300) as acquired:
        if not acquired:
            async with background_session() as db:
                await canaries.record_pass(
                    db, "rating_seed_import", {"skipped": True}
                )
            return
        try:
            async with asyncio.timeout(RATING_SEED_JOB_TIMEOUT_SECONDS):
                async with background_session() as db:
                    report = await seed_ratings(db, budget=RATING_SEED_BUDGET)
                    # The only place the shape of a pass is visible: a tick
                    # that checked forty titles and seeded none is a source
                    # that stopped answering, and from anywhere else it looks
                    # exactly like a catalogue with nothing left to do.
                    logger.info("Rating seed pass finished: %s", report)
                    await canaries.record_pass(db, "rating_seed_import", report)
        except TimeoutError:
            await background_engine.dispose()
            logger.warning(
                "Rating seed pass reached its %s-second deadline; the titles "
                "it did reach keep their stamps",
                RATING_SEED_JOB_TIMEOUT_SECONDS,
            )
        except SQLAlchemyError:
            await background_engine.dispose()
            logger.exception(
                "Rating seed database connection failed; "
                "the background pool was reset for the next run"
            )


async def refresh_home_shelves_job() -> None:
    async with redis_lock_manager.lock("home-shelf-refresh", ttl=180) as acquired:
        if not acquired:
            return
        try:
            async with asyncio.timeout(HOME_SHELF_JOB_TIMEOUT_SECONDS):
                async with background_session() as db:
                    report = await refresh_home_shelves(db)
                    logger.info("Home shelf refresh finished: %s", report)
                    await canaries.record_pass(db, "home_shelf_refresh", report)
        except TimeoutError:
            await background_engine.dispose()
            logger.warning(
                "Home shelf refresh reached its %s-second deadline; cached shelves remain unchanged",
                HOME_SHELF_JOB_TIMEOUT_SECONDS,
            )
        except SQLAlchemyError:
            await background_engine.dispose()
            logger.exception(
                "Home shelf refresh database connection failed; "
                "the background pool was reset for the next run"
            )


async def check_process_memory_job() -> None:
    """Ask how much memory this process is holding, and whether that is news.

    The only job here that takes no lock and opens no session, and both
    absences are the design rather than an oversight. The lock exists
    everywhere else because `canary_store.write` reads before it writes and
    needs exactly one writer per signal; this signal writes no row, because
    what it measures does not survive a restart and so neither should its
    memory of it. Nothing to write means nothing to serialise.

    What that buys is the property worth having in a canary: this one can
    still report while Redis and PostgreSQL are the things in trouble. Every
    other pass here goes quiet in exactly that case.
    """
    await canaries.check_process_memory()


async def heartbeat_job() -> None:
    """Tell the external switch this deployment is alive -- or say nothing.

    Opens a session and takes no lock, which is the opposite asymmetry from
    `check_process_memory_job` above and is deliberate in both halves. The
    session is needed because the question is what the recurring passes wrote down;
    the lock is not, because this writes nothing, and a ping that depended on
    Redis would stop the moment Redis did -- and Redis stopping is not this
    signal's question. `redis_lock_manager` is fail-open, so the passes keep
    running and keep writing rows without it.

    Sends nothing to Telegram, at any point, on any path. A heartbeat that
    alerted through the very channel whose death it exists to detect would be
    worthless in exactly the case it was built for.

    Fails closed: any exception is a withheld ping. See `heartbeat.check`.

    With no URL configured the check still runs and this logs only when it
    would have withheld, so the decision is exercised in production from the
    first day and an operator can see what the switch would have done before
    paying for one.
    """
    configured = settings.heartbeat_enabled
    try:
        async with background_session() as db:
            reasons = await heartbeat.check(db)
    except Exception:
        logger.exception("The heartbeat could not decide, so no ping was sent")
        return

    if reasons:
        # WARNING rather than an alert, and it is the log that carries this
        # for the reason the docstring gives. A withheld ping is silence: no
        # request of any kind, and in particular no "fail" call -- see the
        # module docstring for why an explicit failure signal is the wrong
        # mechanism here.
        logger.warning(
            "The heartbeat was withheld: %s", "; ".join(reasons)
        )
        return
    if not configured:
        logger.debug("The heartbeat would have been sent, but no switch is configured")
        return
    await heartbeat.ping()


async def send_daily_digest_job() -> None:
    """Say once a day what the passes have been doing, whatever they have been.

    Sent unconditionally, including on a day when everything is wrong: this
    message is the alert channel's only regular proof of life, and one that
    went quiet when things looked bad would go missing at the one moment its
    absence would be read as calm. `heartbeat.digest_lines` carries the rest
    of the argument.

    Locked like every other pass that speaks once per tick.
    """
    async with redis_lock_manager.lock("daily-digest", ttl=300) as acquired:
        if not acquired:
            return
        try:
            async with background_session() as db:
                lines = await heartbeat.digest_lines(db)
            await telegram.send_notice("\n".join(lines))
        except Exception:
            # Swallowed like a canary's, not failed closed like the
            # heartbeat's: a digest that could not be assembled is a missing
            # report, and the next tick of `heartbeat_job` is what notices
            # that the channel stopped working.
            logger.exception("The daily digest could not be sent")


async def check_orphaned_releases_job() -> None:
    """Ask whether any chapter has gone away and not been replaced.

    The one job here with no `asyncio.timeout` around it, and that is the
    point rather than an oversight. Everything this does is a single read, and
    that read is bounded from inside by `SET LOCAL statement_timeout` --
    server-side, so a query that runs long is cancelled by PostgreSQL and its
    connection stays healthy. Cancelling the same query from this side would
    leave a poisoned connection in the pool, which is why the four passes above
    dispose of the whole background pool when their deadline fires. A canary
    cannot afford that remedy: it would take the pool out from under the work
    it exists to watch.

    Locked like the passes it sits beside. `canary_store.write` reads and then
    writes, and its right to do so rests on each signal having exactly one
    writer -- which holds cluster-wide only because every job that writes a
    canary is single-flighted. An unlocked job here would be the first to break
    that, and two containers would each send their own message besides.
    """
    async with redis_lock_manager.lock("orphaned-release-check", ttl=300) as acquired:
        if not acquired:
            return
        try:
            async with background_session() as db:
                await canaries.check_orphaned_releases(db)
                await canaries.record_pass(db, "orphaned_release_check")
        except SQLAlchemyError:
            await background_engine.dispose()
            logger.exception(
                "Orphaned release check database connection failed; "
                "the background pool was reset for the next run"
            )


def configure_logging() -> None:
    """Give the application's own loggers somewhere to write.

    uvicorn configures three loggers of its own -- `uvicorn`, `uvicorn.error`
    and `uvicorn.access`, all with `propagate: False` -- and leaves the root
    logger exactly as the interpreter made it: no handlers, level WARNING. So
    every `logger.info` in this file resolved to "not enabled" and every
    warning went out through `logging.lastResort`, which is bare text on
    stderr with no timestamp and no logger name. The five report lines each
    background pass ends with -- the only place the shape of a pass is
    visible -- had never once been printed.

    Called from `lifespan` rather than at import, so that the test suite and
    the scripts under `app/scripts` keep the logging they set up for
    themselves, and so that nothing is configured twice when a handler is
    already there.

    httpx is pinned above INFO for the same reason `vet_nyora_sources` pins
    it: a sweep tick is a hundred outbound requests, and one line each would
    bury the five reports this exists to show. SQLAlchemy needs no pin --
    `echo=False` holds its loggers at WARNING regardless of the root.

    The second reason is why the pin is not merely tidy: httpx logs the whole
    request line, and the Telegram bot carries its token in the path, so one
    INFO line reads `POST /bot<token>/sendMessage`. Lifting this pin to debug
    something else would put the token in the log as a side effect nobody
    asked for, which is why a test holds it.
    """
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s"
        ))
        root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)


# What APScheduler itself has to say about a pass that did not work, in the
# three shapes that matter here. The slug names the condition for the alert's
# cooldown; the phrase is what a person reads.
#
# `max_instances` is the one worth explaining. The scheduler runs with
# `coalesce=True, max_instances=1`, so a pass that overruns its interval is not
# queued and not killed -- the tick is dropped. The process stays up, the log
# stays quiet, and the work simply stops happening at the rate it is supposed
# to. That silence is the failure this listener exists to break.
# How the scheduler treats every pass, in one named place.
#
# `misfire_grace_time` is the one worth explaining, and it is here because
# leaving it out was not neutral. APScheduler's default is one second, and a
# misfire is not merely reported -- the run is **dropped**. So a garbage
# collection pause, a cold start, a moment of disk contention: any of them
# turns into a pass that silently did not happen, plus a page. This deployment
# has already done it once, to `drain_name_keys_job`, over a stall of 3.99
# seconds.
#
# Sixty seconds. Fifteen times that observed stall, and a fifth of the
# shortest interval here, so a loop genuinely wedged for a minute still drops
# its run and still says so. Deliberately not `None`, which would silence
# `EVENT_JOB_MISSED` altogether and throw away the signal instead of fixing
# its threshold.
#
# Named rather than written inline at the `AsyncIOScheduler` call, because
# inline it is invisible to the test suite, and a tolerance nothing asserts is
# a tolerance that drifts back to one second on the next edit.
SCHEDULER_JOB_DEFAULTS = {
    "coalesce": True,
    "max_instances": 1,
    "misfire_grace_time": 60,
}

_JOB_TROUBLE = {
    EVENT_JOB_ERROR: ("error", "raised"),
    EVENT_JOB_MISSED: ("missed", "was missed"),
    EVENT_JOB_MAX_INSTANCES: ("overran", "overran its window and was skipped"),
}
# `asyncio.create_task` keeps only a weak reference to what it returns. Without
# somewhere to hold it, a send can be collected mid-flight and the alert simply
# never arrives -- the one failure mode an alerting system cannot have.
_alert_tasks: set[asyncio.Task] = set()


def report_job_trouble(event) -> None:
    """Turn one scheduler event into a log line and an alert.

    A plain `def` rather than a coroutine: APScheduler calls its listeners
    synchronously, on the loop thread, and never awaits what they return. The
    send is handed to a task so that a Telegram POST -- ten seconds in the
    worst case -- can never sit between the scheduler and its next tick.

    Nothing here is allowed to raise. A listener that throws loses the event it
    was handling, and losing the report of a failure is worse than the failure.
    """
    slug, phrase = _JOB_TROUBLE.get(event.code, ("unknown", "reported something"))
    exception = getattr(event, "exception", None)
    detail = ""
    if exception is not None:
        # The class first: a mapped transport error often stringifies to
        # nothing at all, and then the class is the only thing left saying
        # what went wrong.
        detail = f": {type(exception).__name__}: {str(exception)[:300]}"
    message = f"Job {event.job_id} {phrase}{detail}"
    logger.error(message)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # A scheduler driven from outside an event loop, which is every test
        # that fires an event by hand. The log line has already gone out.
        return
    task = asyncio.create_task(telegram.send_alert(f"job.{event.job_id}.{slug}", message))
    _alert_tasks.add(task)
    task.add_done_callback(_alert_tasks.discard)


def register_background_jobs(scheduler, *, now=None) -> None:
    """Put the recurring jobs on the scheduler.

    A function rather than a stretch of `lifespan`, because this is the only
    statement of what this deployment does on its own, and while it lived
    inside the startup hook nothing could read it back: `grep add_job
    backend/tests` was empty, so the ids, the intervals and the order of the
    first runs were asserted by nobody.

    `now` is an argument for the same reason. The first runs are staggered
    relative to a single instant -- the feed at +2 minutes, then five sweep
    groups five minutes apart -- and a test that has to guess what
    `datetime.now` returned between seven calls cannot check the stagger, which
    is the only part of this that is a decision rather than a number.
    """
    now = now or datetime.now(timezone.utc)
    scheduler.add_job(
        drain_source_redirect_reports,
        "interval",
        minutes=DELIVERY_INTERVAL_MINUTES,
        id="source_redirect_reports",
        next_run_time=now + timedelta(seconds=90),
    )
    scheduler.add_job(
        sync_mwx_catalog_job,
        "interval",
        minutes=MWX_CATALOG_INTERVAL_MINUTES,
        id="mwx_catalog_sync",
        next_run_time=now + timedelta(minutes=5),
    )
    scheduler.add_job(
        sync_mwx_catalog_metadata_job,
        "interval",
        minutes=MWX_CATALOG_METADATA_INTERVAL_MINUTES,
        id="mwx_catalog_metadata_sync",
        next_run_time=now + timedelta(minutes=MWX_CATALOG_METADATA_FIRST_RUN_MINUTES),
    )
    scheduler.add_job(
        sync_source_feeds_job,
        "interval",
        minutes=SOURCE_FEED_INTERVAL_MINUTES,
        id="source_feed_sync",
        next_run_time=now + timedelta(minutes=SOURCE_FEED_FIRST_RUN_MINUTES),
    )
    scheduler.add_job(
        drain_name_keys_job,
        "interval",
        minutes=NAME_KEY_DRAIN_INTERVAL_MINUTES,
        id="name_key_drain",
        next_run_time=now + timedelta(minutes=NAME_KEY_DRAIN_FIRST_RUN_MINUTES),
    )
    for func, job_id, first_run in (
        (sweep_mangabuff_chapters_job, "source_chapter_sweep_mangabuff",
         SWEEP_MANGABUFF_FIRST_RUN_MINUTES),
        (sweep_mangapoisk_chapters_job, "source_chapter_sweep_mangapoisk",
         SWEEP_MANGAPOISK_FIRST_RUN_MINUTES),
        (sweep_remanga_chapters_job, "source_chapter_sweep_remanga",
         SWEEP_REMANGA_FIRST_RUN_MINUTES),
        (sweep_other_source_chapters_job, "source_chapter_sweep_other",
         SWEEP_OTHER_FIRST_RUN_MINUTES),
        (sweep_mangadex_chapters_job, "source_chapter_sweep_mangadex",
         SWEEP_MANGADEX_FIRST_RUN_MINUTES),
    ):
        scheduler.add_job(
            func,
            "interval",
            minutes=SWEEP_INTERVAL_MINUTES,
            id=job_id,
            next_run_time=now + timedelta(minutes=first_run),
        )
    scheduler.add_job(
        check_orphaned_releases_job,
        "interval",
        minutes=ORPHAN_CHECK_INTERVAL_MINUTES,
        id="orphaned_release_check",
        next_run_time=now + timedelta(minutes=ORPHAN_CHECK_FIRST_RUN_MINUTES),
    )
    scheduler.add_job(
        seed_title_ratings_job,
        "interval",
        minutes=RATING_SEED_INTERVAL_MINUTES,
        id="rating_seed_import",
        next_run_time=now + timedelta(minutes=RATING_SEED_FIRST_RUN_MINUTES),
    )
    scheduler.add_job(
        refresh_home_shelves_job,
        "interval",
        minutes=HOME_SHELF_INTERVAL_MINUTES,
        id="home_shelf_refresh",
        next_run_time=now + timedelta(minutes=HOME_SHELF_FIRST_RUN_MINUTES),
    )
    scheduler.add_job(
        check_process_memory_job,
        "interval",
        minutes=MEMORY_CHECK_INTERVAL_MINUTES,
        id="process_memory_check",
        next_run_time=now + timedelta(minutes=MEMORY_CHECK_FIRST_RUN_MINUTES),
    )
    scheduler.add_job(
        heartbeat_job,
        "interval",
        minutes=HEARTBEAT_INTERVAL_MINUTES,
        id="heartbeat",
        next_run_time=now + timedelta(minutes=HEARTBEAT_FIRST_RUN_MINUTES),
    )
    # Registered unconditionally, although `HEARTBEAT_PING_URL` ships empty.
    # A job list that changes with configuration is a job list that cannot be
    # read off this function, and being readable is this function's whole
    # reason for existing. The precedent is already here: the canaries are
    # always registered and `send_alert` is what decides.
    #
    # The only `cron` job, and `timezone` is given explicitly rather than
    # inherited -- see `DIGEST_HOUR_UTC`. No `next_run_time`: a fixed hour
    # means the trigger already knows when the first one is, and passing one
    # would put a digest at whatever minute the container happened to boot.
    scheduler.add_job(
        send_daily_digest_job,
        "cron",
        hour=DIGEST_HOUR_UTC,
        minute=DIGEST_MINUTE,
        timezone=timezone.utc,
        id="daily_digest",
    )
    # Registered here rather than in `lifespan` for the reason the jobs are:
    # this function is the one statement of what the deployment does on its
    # own, and a watch that lives somewhere else is a watch nothing reads back.
    scheduler.add_listener(
        report_job_trouble,
        EVENT_JOB_ERROR | EVENT_JOB_MISSED | EVENT_JOB_MAX_INSTANCES,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    # Before the pool below takes its first worker, because what this settles
    # is what a worker does with the page image it just freed. Logged rather
    # than asserted: an image without glibc still boots, it just holds more.
    configure_allocator()
    # Every blocking source fetch goes through asyncio.to_thread, whose default
    # pool is min(32, cpu_count + 4) -- six threads on a two-core box. The MWX
    # image ceiling, the per-source HTML ceilings and the chapter upload writes
    # all queued behind those six, so the semaphores were measuring a queue
    # they did not control. Sized above MWX_IMAGE_CONCURRENCY (enforced in
    # Settings) so the semaphore is the real limit and the rest still runs.
    # Starlette's own `def` endpoints use anyio's separate limiter, not this
    # -- and today nothing uses it, since every API endpoint is `async def`,
    # so this pool is the whole of this process's thread ramp.
    #
    # That ramp was the dominant term in how much memory this process holds:
    # about 14 MiB per worker, kept for the life of the process, because a
    # freed page image stayed on the worker's arena. `configure_allocator`
    # above is what stops that, so 14 MiB is now a historical figure -- and
    # `canaries.check_process_memory` still prices the ramp at it, because
    # re-deriving it needs a ramp measured on production and this container
    # is not it. `docs/tech-debt.md` carries what that takes.
    blocking_pool = ThreadPoolExecutor(
        max_workers=settings.BLOCKING_THREAD_POOL_SIZE, thread_name_prefix="blocking"
    )
    asyncio.get_running_loop().set_default_executor(blocking_pool)
    scheduler = AsyncIOScheduler(job_defaults=SCHEDULER_JOB_DEFAULTS)
    register_background_jobs(scheduler)
    scheduler.start()

    if settings.telegram_linking_enabled:
        try:
            await external_identity.register_telegram_webhook()
        except Exception:
            # Linking is optional. A Telegram outage or a bad webhook must not
            # keep the catalogue and reader from booting.
            logger.exception("Telegram account-link webhook could not be registered")

    # Awaited, not handed to `asyncio.create_task`. The thing this reports is
    # a container that keeps restarting, and a loop that comes back round in
    # two seconds collects the task long before a Telegram POST finishes --
    # so the one message about a crash loop would be the one message a crash
    # loop reliably loses. Bounded and swallowed instead, because a boot that
    # hangs on its own announcement is a worse outage than a missing one.
    try:
        async with asyncio.timeout(heartbeat.STARTUP_REPORT_DEADLINE):
            async with background_session() as db:
                await heartbeat.report_start(db)
    except Exception:
        logger.exception("This process could not announce that it had started")

    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
        await chapter_provider_registry.close_all()
        await redis_lock_manager.close()
        await page_list_cache.close()
        await catalog_cache.close()
        await personal_recommendation_service.close()
        await close_image_clients()
        await rate_limiter.close()
        await telegram.close_client()
        await github_issues.close_client()
        await external_identity.close_client()
        await close_email_sender()
        # wait=False: a source read can be thirty seconds out, and stopping the
        # container should not wait for it.
        blocking_pool.shutdown(wait=False, cancel_futures=True)
        await engine.dispose()
        await background_engine.dispose()


# The schema is closed on a public server: it is a browsable index of every
# admin route, and it invites the sync endpoints to be tried by hand.
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    docs_url=None if settings.is_production else "/api/docs",
    redoc_url=None if settings.is_production else "/api/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(catalog.router, prefix="/api/catalog", tags=["catalog"])
app.include_router(chapter_refresh.router, prefix="/api/refresh", tags=["refresh"])
app.include_router(recommendations.router, prefix="/api/catalog", tags=["recommendations"])
app.include_router(
    recommendations.personal_router,
    prefix="/api/recommendations",
    tags=["personal recommendations"],
)
app.include_router(search.router, prefix="/api/search", tags=["search"])
app.include_router(users.router, prefix="/api/users", tags=["users"])
app.include_router(profile_stats.router, prefix="/api/users", tags=["users"])
app.include_router(profile_avatar.router, prefix="/api/users", tags=["users"])
app.include_router(friends.router, prefix="/api/friends", tags=["friends"])
app.include_router(external_accounts.router, prefix="/api/external-accounts", tags=["external-accounts"])
app.include_router(library.router, prefix="/api/library", tags=["library"])
app.include_router(notifications.router, prefix="/api/notifications", tags=["notifications"])
app.include_router(wallet.router, prefix="/api/wallet", tags=["wallet"])
app.include_router(collections.router, prefix="/api/collections", tags=["collections"])
app.include_router(ratings.router, prefix="/api/ratings", tags=["ratings"])
app.include_router(social.router, prefix="/api/social", tags=["social"])
app.include_router(reviews.router, prefix="/api/social", tags=["reviews"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
app.include_router(mangadex.router, prefix="/api/mangadex", tags=["mangadex"])
app.include_router(nyora.router, prefix="/api/nyora", tags=["nyora"])
app.include_router(covers.router, prefix="/api/covers", tags=["covers"])
app.include_router(feedback.router, prefix="/api/feedback", tags=["feedback"])
app.include_router(mwx.router, prefix="/api/mwx", tags=["mwx"])
app.include_router(teams.router, prefix="/api/teams", tags=["teams"])
app.include_router(uploads.router, prefix="/api/uploads", tags=["uploads"])


def _pool_usage(pool_engine, ceiling: int) -> dict:
    """What a connection pool is doing, so the cliff is visible before it.

    `in_use` climbing towards `ceiling` is the only early warning this shape of
    failure gives. The pool queues rather than refuses, so response times stay
    flat right up until the queue stops draining -- by which point the graph
    that would have shown it coming is the one nobody was keeping.
    """
    pool = pool_engine.pool
    if not hasattr(pool, "checkedout"):
        # SQLite in tests, which is pooled by a class that counts nothing.
        return {"pooled": False}
    return {"in_use": pool.checkedout(), "idle": pool.checkedin(), "ceiling": ceiling}


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "version": settings.APP_VERSION,
        # Whether this deploy can tell anyone when a pass stops working. Read
        # from outside after a rollout: a server that is healthy and silent
        # looks exactly like a server that is healthy and cannot speak.
        "alerts": settings.alerts_enabled,
        # And whether anything would notice if it could not. The line above
        # says the server can speak; this one says somebody is listening for
        # it to stop -- and with no switch configured, nothing is.
        "heartbeat": settings.heartbeat_enabled,
        "db_pools": {
            "requests": _pool_usage(
                engine, settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW
            ),
            "background": _pool_usage(
                background_engine,
                settings.DB_BACKGROUND_POOL_SIZE + settings.DB_BACKGROUND_MAX_OVERFLOW,
            ),
        },
    }
