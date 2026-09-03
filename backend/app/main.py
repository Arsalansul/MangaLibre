from contextlib import asynccontextmanager

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.api import catalog, search, users, library, ratings, social, reviews, admin, recommendations
from app.database.session import async_session
from app.services.sync_service import SyncService
from app.services.chapter_providers import chapter_provider_registry
from app.services.redis_lock import redis_lock_manager

settings = get_settings()


async def sync_catalog_on_startup() -> None:
    """Продолжить идемпотентную синхронизацию каталога при каждом старте."""
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if not acquired:
            return
        async with async_session() as db:
            sync = SyncService(db)
            await sync.sync_full_catalog(limit_per_page=100)


async def sync_full_catalog_job() -> None:
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if acquired:
            async with async_session() as db:
                sync = SyncService(db)
                await sync.sync_full_catalog(limit_per_page=100)


async def sync_popular_job() -> None:
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if acquired:
            async with async_session() as db:
                sync = SyncService(db)
                await sync.sync_popular(limit=50)


async def sync_recent_job() -> None:
    async with redis_lock_manager.lock("catalog-sync", ttl=300) as acquired:
        if acquired:
            async with async_session() as db:
                sync = SyncService(db)
                await sync.sync_recent(limit=50)


@asynccontextmanager
async def lifespan(app: FastAPI):
    scheduler = AsyncIOScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    # Seeding runs once in the scheduler so application startup remains ready to
    # serve health/API requests while the initial catalog is being populated.
    scheduler.add_job(sync_catalog_on_startup, "date", id="initial_catalog_sync")
    scheduler.add_job(sync_full_catalog_job, "interval", hours=12, id="full_catalog_sync")
    scheduler.add_job(sync_popular_job, "interval", hours=3, id="popular_sync")
    scheduler.add_job(sync_recent_job, "interval", hours=3, id="recent_sync")
    scheduler.start()

    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
        await chapter_provider_registry.close_all()
        await redis_lock_manager.close()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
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


@app.get("/api/health")
async def health():
    return {"status": "ok", "version": settings.APP_VERSION}
