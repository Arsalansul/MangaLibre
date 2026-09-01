import logging
import re
import unicodedata
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.database.session import get_db
from app.models.models import Title, Genre
from app.schemas.schemas import TitleListResponse
from app.services.mangadex_service import mangadex_service
from app.services.sync_service import SyncService

router = APIRouter()
logger = logging.getLogger(__name__)


def _normalize_search_text(value: str) -> str:
    """Normalize user input without transliterating or changing its language."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


async def _import_external_results(db: AsyncSession, manga: list[dict]) -> None:
    """Import search candidates independently so one concurrent duplicate cannot
    roll back every useful result.
    """
    sync = SyncService(db)
    for item in manga:
        try:
            await sync.sync_manga(item)
            await db.commit()
        except IntegrityError:
            # A catalog sync may have inserted the same MangaDex id between our
            # SELECT and INSERT. It is already available for the local retry.
            await db.rollback()
        except Exception:
            await db.rollback()
            logger.warning(
                "Could not import MangaDex search result %s",
                item.get("id"),
                exc_info=True,
            )


async def _search_local(
    db: AsyncSession,
    q: str,
    type: Optional[str],
    year: Optional[int],
    genre: Optional[str],
    page: int,
    page_size: int,
):
    query = select(Title)

    if q:
        like = f"%{q}%"
        query = query.where(
            or_(
                func.lower(Title.title).like(like),
                # Casting JSON to text keeps non-ASCII strings as ``\uXXXX`` in
                # PostgreSQL, so Cyrillic can never match. Expand the JSON array
                # into actual text values instead.
                text(
                    "EXISTS ("
                    "SELECT 1 FROM json_array_elements_text("
                    "COALESCE(titles.alt_titles, '[]'::json)"
                    ") AS alt(value) "
                    "WHERE lower(alt.value) LIKE :search_like"
                    ")"
                ).bindparams(search_like=like),
            )
        )
    if type:
        query = query.where(Title.type == type)
    if year:
        query = query.where(Title.year == year)
    if genre:
        query = query.where(Title.genres.any(Genre.name == genre))

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()
    result = await db.execute(
        query.options(selectinload(Title.genres), selectinload(Title.authors))
        .order_by(Title.rating.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return total, result.scalars().all()


@router.get("/", response_model=TitleListResponse)
async def search(
    q: str = Query("", min_length=1),
    type: Optional[str] = None,
    year: Optional[int] = None,
    genre: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """Поиск по локальной БД (по названию и альт. названиям)"""
    normalized_q = _normalize_search_text(q)
    total, titles = await _search_local(
        db, normalized_q, type, year, genre, page, page_size
    )

    # A partial catalog should not make a known MangaDex title undiscoverable.
    # Import only on the first empty result page, then return normal local models
    # with stable IDs so title cards and library links keep working.
    if total == 0 and page == 1:
        try:
            external = await mangadex_service.search_manga(normalized_q)
            manga = external.get("data", [])
            if manga:
                await _import_external_results(db, manga)
                total, titles = await _search_local(
                    db, normalized_q, type, year, genre, page, page_size
                )
        except Exception:
            # Local search remains available when MangaDex is unavailable.
            logger.warning("MangaDex search fallback failed", exc_info=True)

    return TitleListResponse(total=total, items=titles)


@router.get("/mangadex")
async def search_mangadex(
    q: str = Query("", min_length=1),
    limit: int = Query(25, ge=1, le=100),
):
    """Поиск в MangaDex (внешний источник)"""
    try:
        data = await mangadex_service.search_manga(q)
        return data
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ошибка MangaDex: {str(e)}")
