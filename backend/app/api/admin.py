import asyncio
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.database.session import background_session, get_db
from app.core.auth import get_current_admin, get_current_user
from app.models.models import (
    LogicalChapter, MwxCatalogCandidate, SourceTitleMapping, Team, TeamMember, Title,
    TitleRelation, User,
)
from app.core.team_auth import load_team
from app.schemas.schemas import (
    AdminWalletResponse,
    AdminWalletGrantRequest,
    AdminAvatarFrameResponse,
    AdminAvatarFrameUpdate,
    AdminAvatarFrameCreate,
    AdminAvatarFrameRendererResponse,
    AdminLibraPackageResponse,
    AdminLibraPackageCreate,
    AdminLibraPackageUpdate,
    TeamCreateRequest,
    TeamMemberRequest,
    TeamPublic,
    WalletHistoryResponse,
    WalletTransactionResponse,
)
from app.services.wallet import get_balance, grant_admin_bonus, list_operations, total_balance
from app.services.avatar_frames import (
    FrameAlreadyExistsError, UnknownFrameError, UnsupportedRendererError,
    admin_frame_catalog, admin_renderer_catalog, create_admin_frame, update_admin_frame,
)
from app.services.libra_package_admin import (
    PackageAlreadyExistsError, PackageNotFoundError, StalePackageVersionError,
    create_admin_package, list_admin_packages, update_admin_package,
)
from app.services.sync_service import SyncService
from app.services.source_sweep import sweep_sources, sweepable_source_keys
from app.services.chapter_providers import TitleSearchProvider, chapter_provider_registry
from app.services.chapter_providers.base import may_create_titles
from app.core.config import get_settings
from app.services.cover_urls import public_cover_url
from app.services.content_rating import PUBLIC_VALUES, VALUES
from app.services.mwx_catalog import import_mwx_title
from app.services.mwx_metadata import enforce_source_age_rating
from app.services.title_match import edition_marks, same_work, score_match
from app.services.title_merge import merge_titles
from app.services.external_collections import (
    ImportResult, import_mangabuff_collection, import_mangabuff_collections,
    import_mangadex_list, import_remanga_collections,
)

router = APIRouter()
settings = get_settings()


@router.get("/libra-packages", response_model=list[AdminLibraPackageResponse])
async def list_libra_packages_admin(
    current_user: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
):
    return await list_admin_packages(db)


@router.post("/libra-packages", response_model=AdminLibraPackageResponse, status_code=201)
async def create_libra_package_admin(
    payload: AdminLibraPackageCreate,
    current_user: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
):
    try:
        result = await create_admin_package(db, payload.model_dump(), admin_id=current_user.id)
        await db.commit()
        return result
    except PackageAlreadyExistsError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Пакет с таким идентификатором уже существует")
    except IntegrityError as error:
        await db.rollback()
        original = getattr(error, "orig", None)
        constraint = getattr(original, "constraint_name", None)
        if constraint == "libra_packages_pkey" or "libra_packages.slug" in str(original):
            raise HTTPException(status_code=409, detail="Пакет с таким идентификатором уже существует")
        logger.exception("Failed to create Libra package audit transaction")
        raise


@router.put("/libra-packages/{slug}", response_model=AdminLibraPackageResponse)
async def update_libra_package_admin(
    slug: str, payload: AdminLibraPackageUpdate,
    current_user: User = Depends(get_current_admin), db: AsyncSession = Depends(get_db),
):
    try:
        result = await update_admin_package(db, slug, payload.model_dump(), admin_id=current_user.id)
        await db.commit()
        return result
    except PackageNotFoundError:
        await db.rollback()
        raise HTTPException(status_code=404, detail="Пакет Либр не найден")
    except StalePackageVersionError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Пакет уже изменён другим администратором; обновите страницу")
logger = logging.getLogger(__name__)
external_collection_import_lock = asyncio.Lock()
mangabuff_bulk_status = {
    "state": "idle", "page": 0, "pages": 0, "processed": 0,
    "collections": 0, "titles": 0, "missing": 0, "ambiguous": 0, "skipped": 0,
    "error": None,
}


async def _sync_resolved_mwx_title(title_id: int, source_key: str) -> None:
    """Fetch chapters immediately after an administrator confirms a mapping."""
    async with background_session() as db:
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


class AmbiguousBulkRequest(AmbiguousResolutionRequest):
    """One decision for every source card that turned out to be the same work."""

    candidate_ids: list[int] = Field(min_length=1, max_length=50)


class MangaDexCollectionImportRequest(BaseModel):
    url: str = Field(min_length=1, max_length=300)


class MangaBuffCollectionImportRequest(BaseModel):
    url: str = Field(min_length=1, max_length=300)


class ModerationDecisionRequest(BaseModel):
    action: str = Field(pattern="^(approve|block|recheck|set_rating)$")
    expected_status: str | None = Field(
        default=None,
        pattern="^(public|quarantined|blocked)$",
    )
    content_rating: str | None = Field(
        default=None,
        pattern="^(safe|mature|suggestive|explicit)$",
    )


@router.get("/moderation/titles")
async def moderation_titles(
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=30),
    status: str = Query("quarantined", pattern="^(all|quarantined|blocked|public)$"),
    q: str = Query("", max_length=120),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    del current_user
    filters = []
    if status != "all":
        filters.extend((
            Title.moderation_status == status,
            Title.content_rating.in_(PUBLIC_VALUES),
        ))
    if status == "public":
        filters.append(Title.moderation_override.is_(True))
    if q.strip():
        query = q.strip().casefold()
        search_filters = [Title.search_text.ilike(f"%{query}%")]
        if query.isdigit():
            search_filters.append(Title.id == int(query))
        filters.append(or_(*search_filters))
    total = int(await db.scalar(select(func.count(Title.id)).where(*filters)) or 0)
    titles = (await db.scalars(
        select(Title)
        .where(*filters)
        .options(selectinload(Title.genres), selectinload(Title.source_mappings))
        .order_by(Title.moderation_checked_at.desc().nullslast(), Title.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )).all()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [{
            "id": title.id,
            "title": title.title,
            "localized_titles": title.localized_titles or {},
            "alt_titles": title.alt_titles or [],
            "description": title.description or "",
            "cover_image": public_cover_url(title.cover_image),
            "content_rating": title.content_rating,
            "content_rating_override": title.content_rating_override,
            "moderation_status": title.moderation_status,
            "moderation_reason": title.moderation_reason,
            "moderation_evidence": title.moderation_evidence or [],
            "moderation_checked_at": title.moderation_checked_at,
            "moderation_override": title.moderation_override,
            "genres": [genre.name for genre in title.genres],
            "sources": sorted(mapping.source_key for mapping in title.source_mappings),
        } for title in titles],
    }


@router.post("/moderation/titles/{title_id}")
async def moderate_title(
    title_id: int,
    payload: ModerationDecisionRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    title = await db.scalar(
        select(Title)
        .where(Title.id == title_id)
        .options(selectinload(Title.genres), selectinload(Title.source_mappings))
        .with_for_update()
    )
    if title is None:
        raise HTTPException(404, "Тайтл не найден")
    if (payload.expected_status is not None
            and title.moderation_status != payload.expected_status):
        raise HTTPException(
            409,
            f"Статус тайтла изменился: {title.moderation_status}",
        )
    from app.services.content_moderation import (
        BLOCKED, PUBLIC, apply_automatic_moderation,
    )
    if payload.action == "approve":
        title.moderation_status = PUBLIC
        title.moderation_reason = f"approved_by_admin:{current_user.id}"
        title.moderation_override = True
    elif payload.action == "block":
        title.moderation_status = BLOCKED
        title.moderation_reason = f"blocked_by_admin:{current_user.id}"
        title.moderation_override = True
    elif payload.action == "recheck":
        title.moderation_override = False
        apply_automatic_moderation(
            title,
            genre_names=[genre.name for genre in title.genres],
            source_snapshots=[mapping.metadata_snapshot for mapping in title.source_mappings],
        )
    else:
        if payload.content_rating not in VALUES:
            raise HTTPException(422, "Укажите возрастную категорию")
        title.content_rating = payload.content_rating
        title.content_rating_override = payload.content_rating
        title.is_adult = payload.content_rating in {"suggestive", "explicit"}
    await db.commit()
    return {
        "id": title.id,
        "moderation_status": title.moderation_status,
        "moderation_reason": title.moderation_reason,
        "moderation_evidence": title.moderation_evidence or [],
        "moderation_override": title.moderation_override,
        "content_rating": title.content_rating,
        "content_rating_override": title.content_rating_override,
    }


@router.get("/moderation/titles/{title_id}/cover")
async def moderation_title_cover(
    title_id: int,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Serve a quarantined cover to an administrator without publishing it."""
    del current_user
    title = await db.scalar(select(Title).where(Title.id == title_id))
    if title is None or not title.cover_image:
        raise HTTPException(404, "Обложка не найдена")

    cover_url = public_cover_url(title.cover_image)
    if not cover_url:
        raise HTTPException(404, "Обложка не найдена")

    mangadex_marker = "/api/covers/mangadex/"
    if mangadex_marker in cover_url:
        path = cover_url.split(mangadex_marker, 1)[1]
        manga_id, separator, file_name = path.partition("/")
        if not separator:
            raise HTTPException(404, "Обложка не найдена")
        from app.api.covers import mangadex_cover_response
        response = await mangadex_cover_response(
            manga_id, file_name, require_public=False,
        )
        response.headers["Cache-Control"] = "private, no-store"
        return response

    mwx_marker = "/api/mwx/covers/"
    if mwx_marker in cover_url:
        from app.api.mwx import mwx_cover_response
        response = await mwx_cover_response(title_id, require_public=False)
        response.headers["Cache-Control"] = "private, no-store"
        return response

    return RedirectResponse(
        cover_url,
        status_code=307,
        headers={"Cache-Control": "private, no-store"},
    )


def _collection_import_summary(results) -> dict:
    return {
        "collections": sum(result.collection_id is not None for result in results),
        "titles": sum(result.imported for result in results),
        "missing": sum(result.missing for result in results),
        "ambiguous": sum(result.ambiguous for result in results),
        "skipped": sum(result.skipped is not None for result in results),
    }


def _collection_import_busy() -> bool:
    return external_collection_import_lock.locked() or mangabuff_bulk_status["state"] == "running"


async def _run_mangabuff_bulk_import() -> None:
    async def progress(page: int, pages: int, result: ImportResult | None) -> None:
        mangabuff_bulk_status["page"] = page
        mangabuff_bulk_status["pages"] = pages
        if result is None:
            return
        mangabuff_bulk_status["processed"] += 1
        mangabuff_bulk_status["collections"] += int(result.collection_id is not None)
        mangabuff_bulk_status["titles"] += result.imported
        mangabuff_bulk_status["missing"] += result.missing
        mangabuff_bulk_status["ambiguous"] += result.ambiguous
        mangabuff_bulk_status["skipped"] += int(result.skipped is not None)

    try:
        async with external_collection_import_lock:
            async with background_session() as db:
                await import_mangabuff_collections(db, progress=progress)
        mangabuff_bulk_status["state"] = "complete"
    except Exception as exc:
        logger.warning("MangaBuff bulk collection import failed", exc_info=True)
        mangabuff_bulk_status["state"] = "failed"
        mangabuff_bulk_status["error"] = str(exc)


@router.post("/collections/import/remanga")
async def import_remanga_admin(
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    if _collection_import_busy():
        raise HTTPException(status_code=409, detail="Импорт коллекций уже выполняется")
    async with external_collection_import_lock:
        try:
            return _collection_import_summary(await import_remanga_collections(db))
        except Exception as exc:
            await db.rollback()
            logger.warning("ReManga collection import failed", exc_info=True)
            raise HTTPException(status_code=502, detail=f"ReManga: {exc}") from exc


@router.post("/collections/import/mangadex")
async def import_mangadex_collection_admin(
    payload: MangaDexCollectionImportRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    if _collection_import_busy():
        raise HTTPException(status_code=409, detail="Импорт коллекций уже выполняется")
    async with external_collection_import_lock:
        try:
            return _collection_import_summary([await import_mangadex_list(db, payload.url)])
        except ValueError as exc:
            await db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            await db.rollback()
            logger.warning("MangaDex collection import failed", exc_info=True)
            raise HTTPException(status_code=502, detail=f"MangaDex: {exc}") from exc


@router.post("/collections/import/mangabuff")
async def import_mangabuff_collection_admin(
    payload: MangaBuffCollectionImportRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    if _collection_import_busy():
        raise HTTPException(status_code=409, detail="Импорт коллекций уже выполняется")
    async with external_collection_import_lock:
        try:
            return _collection_import_summary([await import_mangabuff_collection(db, payload.url)])
        except ValueError as exc:
            await db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            await db.rollback()
            logger.warning("MangaBuff collection import failed", exc_info=True)
            raise HTTPException(status_code=502, detail=f"MangaBuff: {exc}") from exc


@router.post("/collections/import/mangabuff/all", status_code=202)
async def import_all_mangabuff_collections_admin(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin),
):
    if _collection_import_busy():
        raise HTTPException(status_code=409, detail="Импорт коллекций уже выполняется")
    mangabuff_bulk_status.update({
        "state": "running", "page": 0, "pages": 0, "processed": 0,
        "collections": 0, "titles": 0, "missing": 0, "ambiguous": 0, "skipped": 0,
        "error": None,
    })
    background_tasks.add_task(_run_mangabuff_bulk_import)
    return dict(mangabuff_bulk_status)


@router.get("/collections/import/mangabuff/status")
async def mangabuff_collection_import_status(
    current_user: User = Depends(get_current_admin),
):
    return dict(mangabuff_bulk_status)


DESCRIPTION_PREVIEW = 400


def _shortened(value: str | None) -> str | None:
    if not value:
        return None
    text = " ".join(value.split())
    return text if len(text) <= DESCRIPTION_PREVIEW else text[:DESCRIPTION_PREVIEW].rstrip() + "…"


def _candidate_match_ids(row: MwxCatalogCandidate) -> list[int]:
    """Which local titles this candidate was found to collide with.

    Rows queued before the ids were stored keep them inside the error text, so
    read that as a fallback rather than making an administrator wait for a
    backfill to reach their page.
    """
    if row.match_ids:
        return [int(value) for value in row.match_ids]
    if row.error and row.error.startswith("multiple exact title matches:"):
        return [int(value) for value in row.error.rsplit(":", 1)[1].split(",") if value.isdigit()]
    return []


def _match_summary(title: Title, score: dict | None, chapters: int, mapped: dict[str, str]) -> dict:
    """One side of the comparison: what separates this title from the others."""
    return {
        "id": title.id, "title": title.title,
        "cover_image": public_cover_url(title.cover_image),
        # One person is stored once per role, and the queue is not asking who
        # drew what -- it is asking whether these are the same people.
        "authors": sorted({author.name for author in title.authors}),
        "year": title.year, "status": title.status,
        "description": _shortened(title.description),
        # Absent on rows queued before the matcher scored anything.
        "score": (score or {}).get("score"),
        "signals": (score or {}).get("signals"),
        # How much of the work is already here, and which sources already
        # deliver it. Two titles sharing a name are rarely equally filled in,
        # and a source already mapped elsewhere cannot be mapped here at all --
        # better to say so than to let the click come back a conflict.
        "chapters": chapters,
        "mapped_sources": mapped,
    }


def _candidate_summary(row: MwxCatalogCandidate) -> dict:
    snapshot = row.metadata_snapshot or {}
    return {
        "id": row.id, "source_key": row.source_key,
        "source_title_id": row.source_title_id,
        # The snapshot's name went through the parser's cleanup; the
        # catalogue one predates it on rows queued before this change.
        "catalog_title": snapshot.get("title") or row.catalog_title,
        "cover_image": row.cover_image,
        "authors": snapshot.get("authors") or [],
        "description": _shortened(snapshot.get("description")),
        "genres": (snapshot.get("genres") or [])[:8],
        "status": snapshot.get("status"),
        "alt_titles": (snapshot.get("alt_titles") or [])[:6],
    }


def _duplicate_pairs(titles: list[Title], chapters: dict[int, int],
                     mapped: dict[int, dict], related: dict[int, set[str]]) -> list[dict]:
    """Which of a group's candidates are themselves one work imported twice.

    The queue asks an administrator to choose between local titles, and often
    there is nothing to choose: the catalogue holds the same manga twice because
    two sources spelled it differently, and every answer to the question as
    asked is wrong. Saying so is worth more than ranking them.

    A pair the catalogue already files as related works is never proposed. A
    sequel shares its predecessor's summary, its author and often its name, so
    it reads to the matcher exactly like a re-import -- and this is the one
    place the catalogue holds an answer of its own: it was told these are two
    works. Measured against the live queue that single rule is what separates
    Superior from Superior Cross, and Count Cain from Godchild.

    Which row survives is not a matter of taste. A title the catalogue itself
    marks as a colouring of another is never the survivor whatever it carries,
    because the merged row keeps its name and the catalogue would be left
    calling the work a copy of itself. Otherwise the row carrying chapters
    readers are part way through, and the mappings that keep them arriving, is
    the one the site has been serving; the other is the copy.
    """
    def substance(title: Title) -> tuple:
        return (bool(edition_marks(title.title)), -chapters.get(title.id, 0),
                -len(mapped.get(title.id, {})), title.id)

    pairs = []
    for index, left in enumerate(titles):
        for right in titles[index + 1:]:
            if (right.mangadex_id in related.get(left.id, set())
                    or left.mangadex_id in related.get(right.id, set())):
                continue
            match = same_work(left, right) or same_work(right, left)
            if match is None:
                continue
            keep, drop = sorted((left, right), key=substance)
            pairs.append({"keep": keep.id, "drop": drop.id,
                          "score": round(match.score, 3), "signals": match.signals})
    return pairs


def _group_key_column():
    """What files a candidate under its work, with a fallback that groups nothing.

    Rows written before the key existed keep it empty; each has to stand on its
    own rather than collapsing into one enormous group of unrelated works.
    """
    return func.coalesce(
        MwxCatalogCandidate.group_key,
        literal("row-") + cast(MwxCatalogCandidate.id, String),
    )


@router.get("/mwx/ambiguous")
async def list_ambiguous_mwx(
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    source: str | None = None,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """The queue as works rather than as source cards.

    Four sites carrying the same manga used to be four identical questions.
    They are one question, and answering it once applies to all four.
    """
    filters = [MwxCatalogCandidate.state == "ambiguous"]
    if source:
        filters.append(MwxCatalogCandidate.source_key == source)
    group_key = _group_key_column()
    total = await db.scalar(select(func.count()).select_from(
        select(group_key).where(*filters).group_by(group_key).subquery()
    ))
    cards = await db.scalar(select(func.count()).select_from(MwxCatalogCandidate).where(*filters))
    keys = (await db.execute(
        select(group_key).where(*filters).group_by(group_key)
        .order_by(func.max(MwxCatalogCandidate.updated_at).desc(), group_key)
        .offset((page - 1) * limit).limit(limit)
    )).scalars().all()
    empty = {"items": [], "total": total or 0, "cards": cards or 0, "page": page, "limit": limit}
    if not keys:
        return empty
    rows = (await db.execute(
        select(MwxCatalogCandidate).where(*filters, group_key.in_(keys))
        .order_by(MwxCatalogCandidate.source_key, MwxCatalogCandidate.id)
    )).scalars().all()
    candidate_matches = {row.id: _candidate_match_ids(row) for row in rows}
    wanted = {title_id for ids in candidate_matches.values() for title_id in ids}
    # Only the titles this page argues about. The queue used to read every
    # title in the database to draw twenty-five rows.
    by_id, chapters, mapped, related = {}, {}, {}, {}
    if wanted:
        by_id = {title.id: title for title in (await db.execute(
            select(Title).where(Title.id.in_(wanted))
            .options(selectinload(Title.authors), selectinload(Title.genres))
        )).scalars().all()}
        chapters = dict((await db.execute(
            select(LogicalChapter.title_id, func.count())
            .where(LogicalChapter.title_id.in_(wanted)).group_by(LogicalChapter.title_id)
        )).all())
        for title_id, source_key, source_title_id in (await db.execute(
            select(SourceTitleMapping.title_id, SourceTitleMapping.source_key,
                   SourceTitleMapping.source_title_id)
            .where(SourceTitleMapping.title_id.in_(wanted))
        )).all():
            mapped.setdefault(title_id, {})[source_key] = source_title_id
        for title_id, related_id in (await db.execute(
            select(TitleRelation.title_id, TitleRelation.related_mangadex_id)
            .where(TitleRelation.title_id.in_(wanted))
        )).all():
            related.setdefault(title_id, set()).add(related_id)
    members: dict[str, list[MwxCatalogCandidate]] = {key: [] for key in keys}
    for row in rows:
        members.setdefault(row.group_key or f"row-{row.id}", []).append(row)
    items = []
    for key in keys:
        group = members.get(key) or []
        if not group:
            continue
        # Scored here rather than read back off the row. What the row stores is
        # a comparison made on the day the card was queued, and the local
        # titles have moved since: another source supplying the author that was
        # missing turns "authors differ" into agreement, and showing an
        # administrator a verdict the catalogue no longer holds is worse than
        # showing none. Only the card's own metadata cannot be refreshed --
        # re-reading the source page to draw a queue row is a request per row --
        # so the stored ranking stands for rows that kept no snapshot.
        #
        # Sources disagree about how much they know, so a title keeps the best
        # score any card in the group gave it.
        best: dict[int, dict] = {}
        for row in group:
            entries = ([score_match(row.metadata_snapshot, by_id[title_id]).as_dict()
                        for title_id in candidate_matches[row.id] if title_id in by_id]
                       if row.metadata_snapshot else (row.match_scores or []))
            for entry in entries:
                title_id = entry.get("title_id")
                if title_id in by_id and (entry.get("score") or 0) > (best.get(title_id, {}).get("score") or -1):
                    best[title_id] = entry
        ranked = sorted(
            {title_id for row in group for title_id in candidate_matches[row.id] if title_id in by_id},
            key=lambda title_id: (-(best.get(title_id, {}).get("score") or 0), title_id),
        )
        first = group[0].metadata_snapshot or {}
        items.append({
            "key": key,
            "title": first.get("title") or group[0].catalog_title,
            "sources": [_candidate_summary(row) for row in group],
            "matches": [
                _match_summary(by_id[title_id], best.get(title_id),
                               chapters.get(title_id, 0), mapped.get(title_id, {}))
                for title_id in ranked
            ],
            "duplicates": _duplicate_pairs(
                [by_id[title_id] for title_id in ranked], chapters, mapped, related),
        })
    return {**empty, "items": items}


def _refuse_creation_this_source_cannot_make(source_key: str) -> None:
    """Stop a decision the source cannot honour before anything is written.

    Some sources may only be mapped onto titles the catalogue already has --
    Nyora, whose covers are loopback URLs that die with the helper process
    that served them. Asking for a new title from one is a question with no
    good answer, so it is refused with the reason and not with a 500 from
    somewhere deeper in the import.
    """
    try:
        provider = chapter_provider_registry.get(source_key)
    except LookupError as exc:
        raise HTTPException(status_code=422, detail=f"Источник {source_key} не подключён") from exc
    if not may_create_titles(provider):
        raise HTTPException(
            status_code=422,
            detail=f"Источник {source_key} можно только привязывать к существующим тайтлам",
        )


async def _apply_resolution(db: AsyncSession, candidate: MwxCatalogCandidate,
                            action: str, title_id: int | None) -> dict:
    """Carry out one decision about one source card."""
    candidate.match_ids = candidate.match_scores = None
    if action == "skip":
        candidate.state, candidate.error = "skipped", "skipped by administrator"
        await db.commit()
        return {"state": "skipped"}
    if action == "create":
        candidate_id, source_key = candidate.id, candidate.source_key
        _refuse_creation_this_source_cannot_make(source_key)
        try:
            title = await import_mwx_title(
                db,
                source_key=source_key,
                source_title_id=candidate.source_title_id,
                searched_title=candidate.catalog_title,
                force_create=True,
            )
        except (LookupError, ValueError) as exc:
            # A refusal by the import itself: an unregistered source, a source
            # this path does not know how to read, or a title that already
            # holds the identifier this one would have taken. None of those is
            # the server going wrong, and a 500 tells the administrator only
            # that something did -- not that "привязать" is the way out.
            await db.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        candidate = await db.get(MwxCatalogCandidate, candidate_id)
        candidate.state, candidate.title_id, candidate.error = "imported", title.id, None
        candidate.match_ids = candidate.match_scores = None
        await db.commit()
        return {"state": "imported", "title_id": title.id}
    if title_id is None:
        raise HTTPException(status_code=422, detail="Укажите локальный ID тайтла")
    title = await db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    await _link_candidate_to_title(db, candidate, title)
    await db.commit()
    return {"state": "imported", "title_id": title.id}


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
    source_key = candidate.source_key
    result = await _apply_resolution(db, candidate, payload.action, payload.title_id)
    if result.get("title_id"):
        background_tasks.add_task(_sync_resolved_mwx_title, result["title_id"], source_key)
    return result


@router.post("/mwx/ambiguous/resolve")
async def resolve_ambiguous_mwx_group(
    payload: AmbiguousBulkRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Apply one decision to every source card of the same work.

    A failure on one card is reported rather than raised: the other sites are
    still the same work, and undoing the ones that did land would leave the
    administrator with the same queue and less information.
    """
    # Identifiers rather than instances: a rollback below expires every loaded
    # row, and reading an expired attribute afterwards is a second query the
    # caller never asked for -- one that cannot even run from here.
    rows = (await db.execute(select(MwxCatalogCandidate.id, MwxCatalogCandidate.source_key).where(
        MwxCatalogCandidate.id.in_(payload.candidate_ids),
        MwxCatalogCandidate.state == "ambiguous",
    ).order_by(MwxCatalogCandidate.id))).all()
    if not rows:
        raise HTTPException(status_code=404, detail="Спорные привязки не найдены")
    title_id, action = payload.title_id, payload.action
    resolved, failed = [], []
    for candidate_id, source_key in rows:
        row = await db.get(MwxCatalogCandidate, candidate_id)
        try:
            result = await _apply_resolution(db, row, action, title_id)
        except HTTPException as exc:
            await db.rollback()
            failed.append({"id": candidate_id, "source_key": source_key, "detail": exc.detail})
            continue
        resolved.append(candidate_id)
        if result.get("title_id"):
            # The first card creates the title; the rest of the group joins it,
            # which is the whole point of deciding once.
            title_id, action = result["title_id"], "link"
            background_tasks.add_task(_sync_resolved_mwx_title, result["title_id"], source_key)
    return {"resolved": resolved, "failed": failed, "title_id": title_id}


class TitleMergeRequest(BaseModel):
    """Which of two catalogue rows survives, and which is folded into it."""

    keep_id: int = Field(ge=1)
    drop_id: int = Field(ge=1)


class MergeAndLinkRequest(TitleMergeRequest):
    """Merge a duplicate pair and attach the queue cards in one decision."""

    candidate_ids: list[int] = Field(min_length=1, max_length=50)


async def _link_candidate_to_title(
    db: AsyncSession, candidate: MwxCatalogCandidate, title: Title,
) -> None:
    """Write the link half of an ambiguity decision without committing it."""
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
    enforce_source_age_rating(title, candidate.metadata_snapshot or {})
    mapping.source_title_id = candidate.source_title_id
    mapping.confirmed = True
    candidate.state, candidate.title_id, candidate.error = "imported", title.id, None
    candidate.match_ids = candidate.match_scores = None


async def _settle_queue_after_merge(db: AsyncSession, keep_id: int, drop_id: int) -> int:
    """Answer the queue questions the merge just made answerable.

    A card that could not choose between two rows has nothing left to choose
    between once they are one row. Rewriting the evidence rather than leaving a
    dropped id inside it is what takes the group off the page, and a card left
    with a single candidate goes back to the import pass, which is the one place
    that also writes the mapping, the genres and the authors.
    """
    settled = 0
    query = select(MwxCatalogCandidate).where(
        MwxCatalogCandidate.state == "ambiguous",
        MwxCatalogCandidate.match_ids.is_not(None),
    )
    # PostgreSQL can identify the few affected cards with JSONB containment.
    # Tests use SQLite, where a small in-memory scan keeps the service portable.
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        query = query.where(
            cast(MwxCatalogCandidate.match_ids, JSONB).contains([drop_id]))
    rows = (await db.execute(query)).scalars().all()
    for row in rows:
        ids = _candidate_match_ids(row)
        if drop_id not in ids:
            continue
        ids = list(dict.fromkeys(keep_id if value == drop_id else value for value in ids))
        if len(ids) < 2:
            row.state, row.error, row.match_ids, row.match_scores = "pending", None, None, None
            settled += 1
            continue
        # The surviving row keeps the better of the two scores it was given:
        # it now holds the metadata that earned either of them.
        best: dict[int, dict] = {}
        for entry in row.match_scores or []:
            title_id = keep_id if entry.get("title_id") == drop_id else entry.get("title_id")
            if (entry.get("score") or 0) > (best.get(title_id, {}).get("score") or -1):
                best[title_id] = {**entry, "title_id": title_id}
        row.match_ids = ids
        row.match_scores = [best[title_id] for title_id in ids if title_id in best] or None
    return settled


@router.post("/titles/merge")
async def merge_duplicate_titles(
    payload: TitleMergeRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Fold one catalogue row into another when they turned out to be one work.

    Everything attached to the dropped row moves first and the row goes last, in
    one transaction: a half-merged title is worse than either of the two it came
    from. The queue is settled in the same transaction for the same reason.
    """
    try:
        report = await merge_titles(db, payload.keep_id, payload.drop_id)
        report["queue_settled"] = await _settle_queue_after_merge(
            db, payload.keep_id, payload.drop_id)
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    except LookupError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc))
    await db.commit()
    logger.info("Merged title %s into %s by admin %s",
                payload.drop_id, payload.keep_id, current_user.id)
    return report


@router.post("/titles/merge-and-link")
async def merge_duplicates_and_link(
    payload: MergeAndLinkRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Keep one duplicate, remove the other and attach the selected cards.

    The administrator is answering one question, so this is one transaction:
    a source card must never disappear from the queue after a successful merge
    while still waiting for a later scheduler pass to acquire its mapping.
    """
    rows = (await db.execute(select(MwxCatalogCandidate).where(
        MwxCatalogCandidate.id.in_(payload.candidate_ids),
        MwxCatalogCandidate.state == "ambiguous",
    ).order_by(MwxCatalogCandidate.id))).scalars().all()
    if len(rows) != len(set(payload.candidate_ids)):
        raise HTTPException(status_code=404, detail="Спорные привязки не найдены")
    groups = {row.group_key for row in rows}
    proposed = {title_id for row in rows for title_id in _candidate_match_ids(row)}
    if len(groups) != 1 or not {payload.keep_id, payload.drop_id}.issubset(proposed):
        raise HTTPException(
            status_code=422,
            detail="Выбранные тайтлы не принадлежат одной спорной группе",
        )
    try:
        report = await merge_titles(db, payload.keep_id, payload.drop_id)
        report["queue_settled"] = await _settle_queue_after_merge(
            db, payload.keep_id, payload.drop_id)
        keep = await db.get(Title, payload.keep_id)
        for row in rows:
            await _link_candidate_to_title(db, row, keep)
        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        await db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    for source_key in {row.source_key for row in rows}:
        background_tasks.add_task(_sync_resolved_mwx_title, payload.keep_id, source_key)
    logger.info(
        "Merged title %s into %s and linked %s queue cards by admin %s",
        payload.drop_id, payload.keep_id, len(rows), current_user.id,
    )
    return {**report, "resolved": [row.id for row in rows], "title_id": payload.keep_id}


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
    # An explicit administrator rebind is also the recovery action after an
    # adapter fix. Automatic catalogue refreshes deliberately do not clear this
    # state, or the broken parser would start hammering the source again.
    mapping.chapter_refresh_error = None
    mapping.chapter_refresh_failed_at = None
    mapping.chapters_refreshed_at = None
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


@router.post("/sync/sweep")
async def sweep_chapters(
    budget: int = Query(5, ge=1, le=200),
    sources: str | None = Query(None),
    min_age_hours: int = Query(24, ge=0),
    retry_after_hours: int = Query(24 * 7, ge=1),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Один тик обхода источников вручную, до того как его получит планировщик.

    Существует затем, чтобы бюджет каждого источника можно было измерить на
    живой базе, а не угадать: `?sources=mwx-mangabuff&budget=30` отвечает,
    сколько это занимает на самом деле, прежде чем число станет константой.

    Выполняется прямо в запросе, как и `sync/full-catalog` рядом: шестьдесят
    обращений это уже минуты, так что большой бюджет стоит просить только
    через curl, а не из браузера.
    """
    sweepable = await sweepable_source_keys(db)
    if sources is None:
        selected = sweepable
    else:
        selected = [key for key in (part.strip() for part in sources.split(",")) if key]
        # Молча пропустить незнакомый ключ значило бы отвечать "0 обновлено"
        # на опечатку -- ровно то, что выглядит как сломанный источник.
        unknown = [key for key in selected if key not in sweepable]
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"Нечего обходить у источников: {', '.join(unknown)}",
            )
    report = await sweep_sources(
        db,
        budget_per_source=budget,
        min_age=timedelta(hours=min_age_hours),
        retry_after=timedelta(hours=retry_after_hours),
        source_keys=selected,
    )
    return {**report, "sources": selected}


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


@router.get("/avatar-frames", response_model=list[AdminAvatarFrameResponse])
async def list_admin_avatar_frames(
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    return await admin_frame_catalog(db)


@router.get("/avatar-frame-renderers", response_model=list[AdminAvatarFrameRendererResponse])
async def list_admin_avatar_frame_renderers(
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    return await admin_renderer_catalog(db)


@router.post("/avatar-frames", response_model=AdminAvatarFrameResponse, status_code=201)
async def add_admin_avatar_frame(
    payload: AdminAvatarFrameCreate,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await create_admin_frame(db, payload.model_dump())
    except UnsupportedRendererError:
        raise HTTPException(status_code=422, detail="Рендерер не зарегистрирован в этой версии приложения")
    except FrameAlreadyExistsError:
        raise HTTPException(status_code=409, detail="Рамка уже существует")
    await db.commit()
    return result


@router.put("/avatar-frames/{slug}", response_model=AdminAvatarFrameResponse)
async def edit_admin_avatar_frame(
    slug: str,
    payload: AdminAvatarFrameUpdate,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await update_admin_frame(db, slug, payload.model_dump())
    except UnknownFrameError:
        raise HTTPException(status_code=404, detail="Рамка не найдена")
    await db.commit()
    return result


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


@router.get("/wallet/users/{user_id}", response_model=AdminWalletResponse)
async def inspect_user_wallet(
    user_id: int,
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Read-only support view of one user's balance and immutable ledger."""
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    balance = await get_balance(db, user_id)
    total, operations = await list_operations(
        db, user_id, offset=offset, limit=limit
    )
    history = WalletHistoryResponse(
        items=[
            WalletTransactionResponse(
                id=operation.id,
                kind=operation.kind,
                bucket=(
                    operation.entries[0].bucket
                    if len(operation.entries) == 1
                    else "mixed"
                ),
                amount=sum(entry.amount for entry in operation.entries),
                entries=[
                    {"bucket": entry.bucket, "amount": entry.amount}
                    for entry in operation.entries
                ],
                balance_after=operation.balance_after,
                reference_type=operation.reference_type,
                reference_id=operation.reference_id,
                details=operation.details or {},
                created_at=operation.created_at,
            )
            for operation in operations
        ],
        total=total,
        offset=offset,
        limit=limit,
    )
    return AdminWalletResponse(
        user_id=user.id,
        username=user.username,
        balance=total_balance(balance),
        earned=balance.earned_balance if balance else 0,
        purchased=balance.purchased_balance if balance else 0,
        bonus=balance.bonus_balance if balance else 0,
        history=history,
    )


@router.post("/wallet/users/{user_id}/grant", response_model=AdminWalletResponse)
async def grant_user_libra(
    user_id: int,
    payload: AdminWalletGrantRequest,
    current_user: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Grant bonus Libra for support and testing with a visible audit reason."""
    try:
        await grant_admin_bonus(
            db,
            user_id=user_id,
            amount=payload.amount,
            reason=payload.reason,
            admin_id=current_user.id,
        )
    except LookupError:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    await db.commit()
    return await inspect_user_wallet(user_id, 0, 20, current_user, db)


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
