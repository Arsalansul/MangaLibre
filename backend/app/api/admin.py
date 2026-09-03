from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db
from app.core.auth import get_current_admin, get_current_user
from app.models.models import User
from app.services.sync_service import SyncService
from app.services.chapter_providers import chapter_provider_registry
from app.core.config import get_settings

router = APIRouter()
settings = get_settings()


@router.get("/chapter-providers")
async def list_chapter_providers(
    current_user: User = Depends(get_current_admin),
):
    """Показать доступные источники глав и активный источник."""
    providers = []
    for key in chapter_provider_registry.keys():
        provider = chapter_provider_registry.get(key)
        capabilities = provider.capabilities
        providers.append({
            "key": key,
            "active": key == settings.CHAPTER_PROVIDER,
            "capabilities": {
                "provides_pages": capabilities.provides_pages,
                "allows_embedding": capabilities.allows_embedding,
                "allows_proxying": capabilities.allows_proxying,
                "metadata_only": capabilities.metadata_only,
                "supported_languages": sorted(capabilities.supported_languages),
            },
        })
    return {"active": settings.CHAPTER_PROVIDER, "providers": providers}


@router.post("/sync/popular")
async def sync_popular(
    limit: int = 50,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Синхронизировать популярные тайтлы из MangaDex (только админ)"""
    sync = SyncService(db)
    count = await sync.sync_popular(limit=limit)
    return {"synced": count}


@router.post("/sync/recent")
async def sync_recent(
    limit: int = 50,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Синхронизировать новые тайтлы из MangaDex (только админ)"""
    sync = SyncService(db)
    count = await sync.sync_recent(limit=limit)
    return {"synced": count}


@router.post("/sync/popular/no-auth")
async def sync_popular_no_auth(
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
):
    """Синхронизировать популярные тайтлы из MangaDex (без аутентификации)"""
    sync = SyncService(db)
    count = await sync.sync_popular(limit=limit)
    return {"synced": count}


@router.post("/sync/recent/no-auth")
async def sync_recent_no_auth(
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
):
    """Синхронизировать новые тайтлы из MangaDex (без аутентификации)"""
    sync = SyncService(db)
    count = await sync.sync_recent(limit=limit)
    return {"synced": count}


@router.post("/sync/full-catalog")
async def sync_full_catalog(
    limit_per_page: int = 100,
    max_pages: int | None = None,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Принудительно синхронизировать весь доступный каталог MangaDex (админ)."""
    sync = SyncService(db)
    count = await sync.sync_full_catalog(limit_per_page=limit_per_page, max_pages=max_pages)
    return {"synced": count}


@router.post("/sync/full-catalog/no-auth")
async def sync_full_catalog_no_auth(
    limit_per_page: int = 100,
    max_pages: int | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Принудительно синхронизировать весь доступный каталог MangaDex (без аутентификации)."""
    sync = SyncService(db)
    count = await sync.sync_full_catalog(limit_per_page=limit_per_page, max_pages=max_pages)
    return {"synced": count}


@router.post("/sync/titles/{title_id}/chapters")
async def sync_chapters(
    title_id: int,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Синхронизировать главы локального тайтла через активный источник."""
    sync = SyncService(db)
    try:
        count = await sync.sync_title_chapters(title_id)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"synced_chapters": count}
