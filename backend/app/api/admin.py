import logging

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import async_session, get_db
from app.core.auth import get_current_admin, get_current_user
from app.models.models import MwxCatalogCandidate, SourceTitleMapping, Team, TeamMember, Title, User
from app.core.team_auth import load_team
from app.schemas.schemas import TeamCreateRequest, TeamMemberRequest, TeamPublic
from app.services.sync_service import SyncService
from app.services.chapter_providers import TitleSearchProvider, chapter_provider_registry
from app.core.config import get_settings
from app.services.mwx_catalog import import_mwx_title, normalized_name

router = APIRouter()
settings = get_settings()
logger = logging.getLogger(__name__)


async def _sync_resolved_mwx_title(title_id: int, source_key: str) -> None:
    """Fetch chapters immediately after an administrator confirms a mapping."""
    async with async_session() as db:
        try:
            await SyncService(db).sync_title_chapters(title_id, source_key)
        except Exception:
            await db.rollback()
            logger.warning(
                "Chapter sync after MWX ambiguity resolution failed for title_id=%s source=%s",
                title_id,
                source_key,
                exc_info=True,
            )


class AmbiguousResolutionRequest(BaseModel):
    action: str = Field(pattern="^(link|create|skip)$")
    title_id: int | None = Field(default=None, ge=1)


@router.get("/mwx/ambiguous")
async def list_ambiguous_mwx(
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    source: str | None = None,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    filters = [MwxCatalogCandidate.state == "ambiguous"]
    if source:
        filters.append(MwxCatalogCandidate.source_key == source)
    total = await db.scalar(select(func.count()).select_from(MwxCatalogCandidate).where(*filters))
    rows = (await db.execute(
        select(MwxCatalogCandidate).where(*filters)
        .order_by(MwxCatalogCandidate.updated_at.desc(), MwxCatalogCandidate.id)
        .offset((page - 1) * limit).limit(limit)
    )).scalars().all()
    titles = (await db.execute(select(Title))).scalars().all()
    by_id = {title.id: title for title in titles}
    items = []
    for row in rows:
        ids = []
        if row.error and row.error.startswith("multiple exact title matches:"):
            ids = [int(value) for value in row.error.rsplit(":", 1)[1].split(",") if value.isdigit()]
        if not ids:
            key = normalized_name(row.catalog_title)
            ids = [title.id for title in titles if key and key in {
                normalized_name(title.title),
                *(normalized_name(value) for value in (title.localized_titles or {}).values() if isinstance(value, str)),
            }]
        items.append({
            "id": row.id, "source_key": row.source_key,
            "source_title_id": row.source_title_id, "catalog_title": row.catalog_title,
            "cover_image": row.cover_image,
            "matches": [{"id": by_id[i].id, "title": by_id[i].title, "cover_image": by_id[i].cover_image}
                        for i in ids if i in by_id],
        })
    return {"items": items, "total": total or 0, "page": page, "limit": limit}


@router.post("/mwx/ambiguous/{candidate_id}/resolve")
async def resolve_ambiguous_mwx(
    candidate_id: int,
    payload: AmbiguousResolutionRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    candidate = await db.get(MwxCatalogCandidate, candidate_id)
    if candidate is None or candidate.state != "ambiguous":
        raise HTTPException(status_code=404, detail="Спорная привязка не найдена")
    if payload.action == "skip":
        candidate.state, candidate.error = "skipped", "skipped by administrator"
        await db.commit()
        return {"state": "skipped"}
    if payload.action == "create":
        title = await import_mwx_title(
            db,
            source_key=candidate.source_key,
            source_title_id=candidate.source_title_id,
            searched_title=candidate.catalog_title,
            force_create=True,
        )
        candidate = await db.get(MwxCatalogCandidate, candidate_id)
        candidate.state, candidate.title_id, candidate.error = "imported", title.id, None
        await db.commit()
        background_tasks.add_task(_sync_resolved_mwx_title, title.id, candidate.source_key)
        return {"state": "imported", "title_id": title.id}
    if payload.title_id is None:
        raise HTTPException(status_code=422, detail="Укажите локальный ID тайтла")
    title = await db.get(Title, payload.title_id)
    if title is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    owner = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.source_key == candidate.source_key,
        SourceTitleMapping.source_title_id == candidate.source_title_id,
    ))
    if owner is not None and owner.title_id != title.id:
        raise HTTPException(status_code=409, detail="Эта карточка источника уже привязана")
    mapping = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.title_id == title.id,
        SourceTitleMapping.source_key == candidate.source_key,
    ))
    if mapping is not None and mapping.source_title_id != candidate.source_title_id:
        raise HTTPException(
            status_code=409,
            detail="У выбранного тайтла уже есть другая привязка к этому источнику",
        )
    if mapping is None:
        mapping = SourceTitleMapping(title_id=title.id, source_key=candidate.source_key)
        db.add(mapping)
    mapping.source_title_id = candidate.source_title_id
    mapping.confirmed = True
    candidate.state, candidate.title_id, candidate.error = "imported", title.id, None
    await db.commit()
    background_tasks.add_task(_sync_resolved_mwx_title, title.id, candidate.source_key)
    return {"state": "imported", "title_id": title.id}


class SourceMappingRequest(BaseModel):
    # Some source adapters use an opaque URL rather than a numeric provider ID.
    # It is accepted only from an administrator-selected search result.
    source_title_id: str = Field(min_length=1, max_length=2000)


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
    query: str | None = Query(None, max_length=200),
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
    local_names = [title.title]
    if isinstance(title.localized_titles, dict):
        local_names.extend(
            name for language, name in title.localized_titles.items()
            if language in {"en", "en-us", "en-gb"} and isinstance(name, str)
        )
    if isinstance(title.alt_titles, list):
        local_names.extend(name for name in title.alt_titles if isinstance(name, str))
    distinct_names = list(dict.fromkeys(name.strip() for name in local_names if name.strip()))
    search_names = [query.strip()] if query and query.strip() else distinct_names[:8]
    candidates_by_id = {}
    for search_name in search_names:
        for candidate in await provider.search_titles(search_name):
            candidates_by_id.setdefault(candidate.source_id, candidate)
        # An exact primary-title hit is decisive enough; avoid unnecessary
        # external calls through dozens of translated aliases.
        if any(
            " ".join(item.title.casefold().split()) == " ".join(search_name.casefold().split())
            for item in candidates_by_id.values()
        ):
            break
    candidates = tuple(candidates_by_id.values())
    normalized_local_names = {" ".join(name.casefold().split()) for name in distinct_names}
    return {
        "title_id": title_id,
        "provider": provider_key,
        "candidates": [
            {
                "source_title_id": item.source_id,
                "title": item.title,
                "cover_url": item.cover_url,
                "exact_title_match": " ".join(item.title.casefold().split()) in normalized_local_names,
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


# --- Translation teams ---
# Teams are let in by hand rather than signing themselves up: the real workflow
# is a team writing to the site owner, and an open form would fill the directory
# with squatted slugs.


@router.post("/teams", response_model=TeamPublic, status_code=201)
async def create_team(
    payload: TeamCreateRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    if await db.scalar(select(Team.id).where(Team.slug == payload.slug)):
        raise HTTPException(status_code=409, detail="Такой slug уже занят")
    owner = await db.get(User, payload.owner_user_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    team = Team(slug=payload.slug, name=payload.name.strip(), description="")
    db.add(team)
    await db.flush()
    # A team nobody owns could only ever be edited by an admin, so the first
    # member is created in the same transaction as the team.
    db.add(TeamMember(team_id=team.id, user_id=owner.id, role="owner"))
    await db.commit()
    await db.refresh(team)
    return TeamPublic(
        id=team.id,
        slug=team.slug,
        name=team.name,
        description=team.description or "",
        avatar_url=team.avatar_url,
        banner_url=team.banner_url,
        is_verified=team.is_verified,
        links=[],
        titles_count=0,
        chapters_count=0,
    )


@router.post("/teams/{slug}/members", status_code=201)
async def add_team_member(
    slug: str,
    payload: TeamMemberRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    team = await load_team(db, slug)
    if await db.get(User, payload.user_id) is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    member = await db.scalar(select(TeamMember).where(
        TeamMember.team_id == team.id,
        TeamMember.user_id == payload.user_id,
    ))
    if member is None:
        member = TeamMember(team_id=team.id, user_id=payload.user_id)
        db.add(member)
    member.role = payload.role
    await db.commit()
    return {"team_id": team.id, "user_id": payload.user_id, "role": member.role}


@router.delete("/teams/{slug}/members/{user_id}", status_code=204)
async def remove_team_member(
    slug: str,
    user_id: int,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    team = await load_team(db, slug)
    member = await db.scalar(select(TeamMember).where(
        TeamMember.team_id == team.id,
        TeamMember.user_id == user_id,
    ))
    if member is None:
        raise HTTPException(status_code=404, detail="Участник не найден")
    await db.delete(member)
    await db.commit()
    return None


class AdminUserSummary(BaseModel):
    id: int
    username: str
    is_admin: bool


class AdminTeamMember(BaseModel):
    user_id: int
    username: str
    role: str


class TeamVerificationRequest(BaseModel):
    is_verified: bool


@router.get("/users", response_model=list[AdminUserSummary])
async def search_users(
    q: str = Query("", max_length=120),
    limit: int = Query(20, ge=1, le=50),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Who to hand a team to. Matched on the username only.

    A team writes in under the name its members registered with, so that is what
    the administrator has to search by; e-mail addresses have no reason to be
    listed here and are left out of the response.
    """
    query = select(User).order_by(User.username).limit(limit)
    term = q.strip()
    if term:
        query = query.where(User.username.ilike(f"%{term}%"))
    users = (await db.scalars(query)).all()
    return [
        AdminUserSummary(id=user.id, username=user.username, is_admin=user.is_admin)
        for user in users
    ]


@router.get("/teams/{slug}/members", response_model=list[AdminTeamMember])
async def list_team_members(
    slug: str,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Membership is the whole translator role, so this is also the list of who
    can upload as the team."""
    team = await load_team(db, slug)
    rows = (await db.execute(
        select(User.id, User.username, TeamMember.role)
        .join(TeamMember, TeamMember.user_id == User.id)
        .where(TeamMember.team_id == team.id)
        # Owners first, then editors: "owner" sorts before "editor" by accident,
        # so say it rather than lean on it.
        .order_by((TeamMember.role != "owner"), User.username)
    )).all()
    return [AdminTeamMember(user_id=user_id, username=username, role=role) for user_id, username, role in rows]


@router.patch("/teams/{slug}/verification")
async def set_team_verification(
    slug: str,
    payload: TeamVerificationRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """The directory puts verified teams first, and nothing else in the app can
    set the flag: vouching for a team is the site owner's call."""
    team = await load_team(db, slug)
    team.is_verified = payload.is_verified
    await db.commit()
    return {"slug": team.slug, "is_verified": team.is_verified}
