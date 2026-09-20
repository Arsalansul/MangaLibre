import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import and_, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.api import mwx
from app.api import catalog, covers, feedback, search, users, library, ratings, social, reviews, admin, recommendations, mangadex, nyora, teams, uploads
from app.database.session import background_engine, background_session, engine
from app.services.sync_service import SyncService
from app.services.chapter_providers import chapter_provider_registry
from app.services.catalog_cache import catalog_cache
from app.services.image_proxy import close_image_clients
from app.services.page_cache import page_list_cache
from app.services.rate_limit import rate_limiter
from app.services import telegram
from app.services.transactional_email import close_email_sender
from app.services.redis_lock import redis_lock_manager
from app.services.mwx_metadata import refresh_mwx_metadata
from app.services.mwx_catalog import discover_mwx_catalog, enrich_mwx_metadata
from app.models.models import LogicalChapter, SourceRelease, SourceTitleMapping

settings = get_settings()
logger = logging.getLogger(__name__)

# A source that has failed this many times in a row is down rather than
# unlucky, and the pass still has hundreds of mappings from other sources to
# get through. Counted per source and reset by that source's next success, so a
# single awkward title costs nothing.
FAILURES_BEFORE_DROPPING_SOURCE = 5
MWX_CATALOG_JOB_TIMEOUT_SECONDS = 25 * 60
MWX_CATALOG_METADATA_JOB_TIMEOUT_SECONDS = 25 * 60
MWX_CATALOG_PAGES_PER_SOURCE = 10
MWX_CATALOG_INTERVAL_MINUTES = 15


async def sync_catalog_on_startup() -> None:
    """Продолжить идемпотентную синхронизацию каталога при каждом старте."""
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if not acquired:
            return
        async with background_session() as db:
            sync = SyncService(db)
            await sync.sync_full_catalog(limit_per_page=100)


async def sync_full_catalog_job() -> None:
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if acquired:
            async with background_session() as db:
                sync = SyncService(db)
                await sync.sync_full_catalog(limit_per_page=100)


async def sync_popular_job() -> None:
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if acquired:
            async with background_session() as db:
                sync = SyncService(db)
                await sync.sync_popular(limit=50)


async def sync_recent_job() -> None:
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if acquired:
            async with background_session() as db:
                sync = SyncService(db)
                await sync.sync_recent(limit=50)


async def sync_extra_chapter_providers_job() -> None:
    """Refresh mapped non-MangaDex sources only after their retention window.

    Source releases are served directly from the database, so source polling is
    decoupled from title-page visits. A source with no previous releases is
    included to recover incomplete or first-time imports.
    """
    # The lock renews itself every third of its TTL for as long as this pass
    # runs, so the TTL is how long a crashed process keeps the lock rather than
    # how long the pass may take. An hour of it meant that every restart -- and
    # a restart is how the code gets here at all -- silently skipped the pass.
    async with redis_lock_manager.lock("extra-chapter-provider-sync", ttl=300) as acquired:
        if not acquired:
            logger.info("Extra provider sync already running elsewhere; skipping this pass")
            return
        stale_before = datetime.now(timezone.utc) - timedelta(
            hours=settings.EXTRA_PROVIDER_SYNC_INTERVAL_HOURS
        )
        async with background_session() as db:
            metadata_report = await refresh_mwx_metadata(db)
            logger.info("MWX metadata refresh finished: %s", metadata_report)
            mappings = (await db.execute(
                select(
                    SourceTitleMapping.title_id,
                    SourceTitleMapping.source_key,
                    func.max(SourceRelease.updated_at).label("last_synced_at"),
                )
                .outerjoin(LogicalChapter, LogicalChapter.title_id == SourceTitleMapping.title_id)
                .outerjoin(
                    SourceRelease,
                    and_(
                        SourceRelease.logical_chapter_id == LogicalChapter.id,
                        SourceRelease.source_key == SourceTitleMapping.source_key,
                    ),
                )
                .where(
                    SourceTitleMapping.source_key != "mangadex",
                    ~SourceTitleMapping.source_key.like("mwx-%"),
                    ~SourceTitleMapping.source_key.in_(settings.EXTRA_PROVIDER_SYNC_EXCLUDED_KEYS),
                )
                .group_by(SourceTitleMapping.title_id, SourceTitleMapping.source_key)
            )).all()
            sync = SyncService(db)
            failures: dict[str, int] = {}
            synced = failed = skipped = 0
            for title_id, source_key, last_synced_at in mappings:
                if last_synced_at is not None:
                    if last_synced_at.tzinfo is None:
                        last_synced_at = last_synced_at.replace(tzinfo=timezone.utc)
                    if last_synced_at > stale_before:
                        continue
                if failures.get(source_key, 0) >= FAILURES_BEFORE_DROPPING_SOURCE:
                    skipped += 1
                    continue
                try:
                    await sync.sync_title_chapters(title_id, source_key)
                except Exception:
                    await db.rollback()
                    failed += 1
                    failures[source_key] = failures.get(source_key, 0) + 1
                    # A broken source/title must not abort all other sources.
                    logger.warning(
                        "Extra provider sync failed for title_id=%s source=%s",
                        title_id,
                        source_key,
                        exc_info=True,
                    )
                    if failures[source_key] == FAILURES_BEFORE_DROPPING_SOURCE:
                        logger.warning(
                            "Leaving %s alone until the next pass: %s failures in a row",
                            source_key,
                            FAILURES_BEFORE_DROPPING_SOURCE,
                        )
                else:
                    synced += 1
                    failures[source_key] = 0
            # The only place the shape of a pass is visible: without it a source
            # that quietly stopped answering looks exactly like one with nothing
            # new to report.
            logger.info(
                "Extra provider sync finished: %s synced, %s failed, %s skipped",
                synced,
                failed,
                skipped,
            )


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


async def sync_mwx_metadata_job() -> None:
    """Keep MWX title cards fresh; chapter lists are refreshed on title view."""
    async with redis_lock_manager.lock("mwx-metadata-sync", ttl=300) as acquired:
        if not acquired:
            return
        async with background_session() as db:
            metadata_report = await refresh_mwx_metadata(db)
            logger.info("MWX metadata refresh finished: %s", metadata_report)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Every blocking source fetch goes through asyncio.to_thread, whose default
    # pool is min(32, cpu_count + 4) -- six threads on a two-core box. The MWX
    # image ceiling, the per-source HTML ceilings and the chapter upload writes
    # all queued behind those six, so the semaphores were measuring a queue
    # they did not control. Sized above MWX_IMAGE_CONCURRENCY (enforced in
    # Settings) so the semaphore is the real limit and the rest still runs.
    # Starlette's own `def` endpoints use anyio's separate limiter, not this.
    blocking_pool = ThreadPoolExecutor(
        max_workers=settings.BLOCKING_THREAD_POOL_SIZE, thread_name_prefix="blocking"
    )
    asyncio.get_running_loop().set_default_executor(blocking_pool)
    scheduler = AsyncIOScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    if not settings.PAUSE_BACKGROUND_SYNC:
        # Seeding runs once in the scheduler so application startup remains
        # ready to serve health/API requests while the initial catalog is
        # being populated.
        scheduler.add_job(sync_catalog_on_startup, "date", id="initial_catalog_sync")
        scheduler.add_job(sync_full_catalog_job, "interval", hours=12, id="full_catalog_sync")
        scheduler.add_job(sync_popular_job, "interval", hours=3, id="popular_sync")
        scheduler.add_job(sync_recent_job, "interval", hours=3, id="recent_sync")
        scheduler.add_job(
            sync_extra_chapter_providers_job,
            "interval",
            hours=settings.EXTRA_PROVIDER_SYNC_INTERVAL_HOURS,
            id="extra_chapter_provider_sync",
            # An interval job first fires one whole interval after startup, so
            # a daily one never ran on a box restarted more often than daily.
            next_run_time=datetime.now(timezone.utc),
        )
        scheduler.add_job(
            sync_mwx_catalog_job,
            "interval",
            minutes=MWX_CATALOG_INTERVAL_MINUTES,
            id="mwx_catalog_sync",
            next_run_time=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        scheduler.add_job(
            sync_mwx_catalog_metadata_job,
            "interval",
            minutes=5,
            id="mwx_catalog_metadata_sync",
            next_run_time=datetime.now(timezone.utc) + timedelta(minutes=1),
        )
        scheduler.add_job(
            sync_mwx_metadata_job,
            "interval",
            hours=1,
            id="mwx_metadata_sync",
            next_run_time=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
    else:
        logger.info("Background scheduler is paused; no recurring jobs were registered")
    scheduler.start()

    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
        await chapter_provider_registry.close_all()
        await redis_lock_manager.close()
        await page_list_cache.close()
        await catalog_cache.close()
        await close_image_clients()
        await rate_limiter.close()
        await telegram.close_client()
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
app.include_router(recommendations.router, prefix="/api/catalog", tags=["recommendations"])
app.include_router(search.router, prefix="/api/search", tags=["search"])
app.include_router(users.router, prefix="/api/users", tags=["users"])
app.include_router(library.router, prefix="/api/library", tags=["library"])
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
