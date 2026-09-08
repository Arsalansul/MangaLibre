import logging
import re
import unicodedata
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, select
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


# Eight is not a limit anyone will reach by typing a name; it is a ceiling on
# how many index lookups one request can ask the database for.
_MAX_WORDS = 8
_NOT_A_WORD = re.compile(r"[^\w]+", re.UNICODE)


def _search_words(q: str) -> list[str]:
    """The words someone typed, each to be matched on its own.

    One LIKE over the whole string only ever matches a literal substring, so a
    search for "рыцарь живущий" missed a title actually called "Рыцарь, живущий
    одним днём": the comma belongs to the name and not to what anyone types.
    Punctuation, word order and any word in between stop mattering once each
    word has to be found separately.
    """
    words = [word for word in _NOT_A_WORD.split(q) if word]
    return words[:_MAX_WORDS] or ([q] if q else [])


def _name_matches(word: str):
    """One word, against every name the title is known by.

    All of them sit in `search_text`, lowercased and joined, kept current by a
    database trigger. Three places feed it: `title`, the `alt_titles` array,
    and the values of `localized_titles` -- where, for a title MangaDex brought
    in, the Russian name lives and nowhere else, which is why searching in
    Russian once came up empty against a catalogue full of Russian names.

    Reading one plain column rather than expanding JSON per row is what makes
    the trigram index usable, and the index is the difference between a search
    that answers now and one that scans 85 000 rows first.
    """
    return Title.search_text.like(f"%{word}%")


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


def _relevance(q: str):
    """Name it and it comes first.

    Almost every title carries a rating of zero, so ordering by rating alone
    left the order to whatever PostgreSQL happened to return -- a title could
    match a search for its own full name and still sit seventeenth, which the
    six-row autocomplete never reaches. Typing the name exactly, or the start
    of it, now outranks the rest; below that it is rating as before.
    """
    if not q:
        return ()
    name = func.lower(Title.title)
    return (
        case((name == q, 0), (name.like(f"{q}%"), 1), (name.like(f"%{q}%"), 2), else_=3),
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
        query = query.where(and_(*(_name_matches(word) for word in _search_words(q))))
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
        .order_by(*_relevance(q), Title.rating.desc(), Title.id)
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
