from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db
from app.core.auth import get_current_admin, get_current_user
from app.models.models import SourceTitleMapping, Title, User
from app.services.sync_service import SyncService
from app.services.chapter_providers import TitleSearchProvider, chapter_provider_registry
from app.core.config import get_settings

router = APIRouter()
settings = get_settings()


class SourceMappingRequest(BaseModel):
    source_title_id: str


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


@router.get("/chapter-providers/{provider_key}/titles/{title_id}/candidates")
async def find_source_title_candidates(
    provider_key: str,
    title_id: int,
    query: str | None = None,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Find mappings without automatically trusting a title-name match."""
    title = await db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    try:
        provider = chapter_provider_registry.get(provider_key)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not isinstance(provider, TitleSearchProvider):
        raise HTTPException(status_code=409, detail="Источник не поддерживает поиск тайтлов")
    candidates = await provider.search_titles(query or title.title)
    normalized_local = " ".join(title.title.casefold().split())
    return {
        "title_id": title_id,
        "provider": provider_key,
        "candidates": [
            {
                "source_title_id": item.source_id,
                "title": item.title,
                "cover_url": item.cover_url,
                "exact_title_match": " ".join(item.title.casefold().split()) == normalized_local,
            }
            for item in candidates
        ],
    }


@router.put("/chapter-providers/{provider_key}/titles/{title_id}/mapping")
async def set_source_title_mapping(
    provider_key: str,
    title_id: int,
    payload: SourceMappingRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Confirm an administrator-selected source title mapping."""
    try:
        chapter_provider_registry.get(provider_key)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if await db.get(Title, title_id) is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    owner = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.source_key == provider_key,
        SourceTitleMapping.source_title_id == payload.source_title_id,
    ))
    if owner is not None and owner.title_id != title_id:
        raise HTTPException(status_code=409, detail="Этот source title уже связан с другим тайтлом")
    mapping = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.title_id == title_id,
        SourceTitleMapping.source_key == provider_key,
    ))
    if mapping is None:
        mapping = SourceTitleMapping(title_id=title_id, source_key=provider_key)
        db.add(mapping)
    mapping.source_title_id = payload.source_title_id
    mapping.confirmed = True
    await db.commit()
    return {"title_id": title_id, "provider": provider_key, "source_title_id": payload.source_title_id}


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
    provider: str | None = Query(None),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Синхронизировать главы локального тайтла через активный источник."""
    sync = SyncService(db)
    try:
        count = await sync.sync_title_chapters(title_id, provider)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"synced_chapters": count}
