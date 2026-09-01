import logging
import re
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, cast, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import selectinload
from typing import Annotated, Optional, List

from app.database.session import get_db
from app.models.models import Title, Genre, Author, Chapter
from app.schemas.schemas import TitleResponse, TitleListResponse, ChapterResponse, TitleUpdate
from app.services.mangadex_service import mangadex_service
from app.services.sync_service import SyncService

router = APIRouter()
logger = logging.getLogger(__name__)

# Общие опции для загрузки связей тайтла (нужны схемам TitleResponse/TitleListResponse)
TITLE_LOAD_OPTIONS = (selectinload(Title.genres), selectinload(Title.authors))


@router.get("/", response_model=TitleListResponse)
async def get_catalog(
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    type: Optional[str] = None,
    status: Optional[str] = None,
    genre: Optional[str] = None,
    tag: Optional[str] = None,
    year: Optional[int] = Query(None, ge=1900, le=2100),
    age: Optional[str] = Query(None, regex="^(safe|adult)$"),
    min_rating: Optional[float] = Query(None, ge=0, le=10),
    min_chapters: Optional[int] = Query(None, ge=0),
    chapter_language: Optional[str] = Query(
        None,
        regex="^(ru|en|ja|ko|zh)$",
        description="Filter by languages with available chapters",
    ),
    title_language: Optional[str] = Query(None, regex="^(ru|en|ja|ko|zh)$"),
    sort: str = Query("rating", regex="^(rating|created_at|title|year)$"),
    order: Optional[str] = Query(None, regex="^(asc|desc)$"),
    db: AsyncSession = Depends(get_db),
):
    offset = (page - 1) * limit

    query = select(Title)
    count_query = select(func.count(Title.id))

    filters = []
    if type:
        filters.append(Title.type == type)
    if status:
        filters.append(Title.status == status)
    if year:
        filters.append(Title.year == year)
    if genre:
        filters.append(Title.genres.any(or_(Genre.slug == genre, Genre.name == genre)))
    if tag:
        filters.append(Title.genres.any(or_(Genre.slug == tag, Genre.name == tag)))
    if age == "safe":
        filters.append(Title.is_adult.is_(False))
    elif age == "adult":
        filters.append(Title.is_adult.is_(True))
    if min_rating is not None:
        filters.append(Title.rating >= min_rating)
    # `title_language` was the original, misleading public parameter name. Keep
    # it as an alias for bookmarked URLs/API clients, with the new name taking
    # precedence if both are supplied.
    requested_chapter_language = chapter_language or title_language
    if min_chapters is not None:
        local_count_conditions = [Chapter.title_id == Title.id]
        if requested_chapter_language:
            local_count_conditions.append(
                Chapter.language == requested_chapter_language
            )
        legacy_local_count = (
            select(func.count(func.distinct(Chapter.chapter_number)))
            .where(*local_count_conditions)
            .correlate(Title)
            .scalar_subquery()
        )

        stored_counts = cast(Title.chapter_counts_by_language, JSONB)
        if requested_chapter_language:
            # JSON `null`/a missing key becomes SQL NULL, allowing progressively
            # enriched metadata to fall back to MangaDex's lastChapter hint.
            exact_count = cast(
                stored_counts[requested_chapter_language].astext,
                Integer,
            )
        else:
            count_rows = func.jsonb_each_text(stored_counts).table_valued(
                "language", "chapter_count"
            ).render_derived()
            exact_count = (
                select(func.max(cast(count_rows.c.chapter_count, Integer)))
                .select_from(count_rows)
                .correlate(Title)
                .scalar_subquery()
            )

        effective_chapter_count = func.coalesce(
            exact_count,
            Title.chapter_count_hint,
            legacy_local_count,
            0,
        )
        filters.append(effective_chapter_count >= min_chapters)
    if requested_chapter_language:
        has_stored_chapter = (
            select(Chapter.id)
            .where(
                Chapter.title_id == Title.id,
                Chapter.language == requested_chapter_language,
            )
            .correlate(Title)
            .exists()
        )
        available_languages = cast(Title.available_chapter_languages, JSONB)
        metadata_is_legacy = or_(
            Title.available_chapter_languages.is_(None),
            func.jsonb_array_length(available_languages) == 0,
        )
        filters.append(
            or_(
                available_languages.contains([requested_chapter_language]),
                and_(metadata_is_legacy, has_stored_chapter),
            )
        )

    if filters:
        query = query.where(and_(*filters))
        count_query = count_query.where(and_(*filters))

    sort_columns = {
        "rating": Title.rating,
        "created_at": Title.created_at,
        "title": Title.title,
        "year": Title.year,
    }
    sort_column = sort_columns[sort]
    sort_order = order or ("asc" if sort == "title" else "desc")
    query = query.order_by(
        sort_column.asc() if sort_order == "asc" else sort_column.desc(),
        Title.id.asc(),
    )

    query = query.offset(offset).limit(limit)
    query = query.options(*TITLE_LOAD_OPTIONS)
    result = await db.execute(query)
    titles = result.scalars().all()

    total_result = await db.execute(count_query)
    total = total_result.scalar()

    return {"total": total, "items": titles}


@router.get("/genres")
async def get_genres(db: AsyncSession = Depends(get_db)):
    """Жанры, доступные для фильтра каталога."""
    result = await db.execute(select(Genre).order_by(Genre.name.asc()))
    return [{"id": item.id, "name": item.name, "slug": item.slug} for item in result.scalars()]


@router.get("/popular", response_model=TitleListResponse)
async def get_popular(
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Title)
        .options(*TITLE_LOAD_OPTIONS)
        .order_by(Title.rating.desc())
        .limit(limit)
    )
    titles = result.scalars().all()
    return {"total": len(titles), "items": titles}


@router.get("/new", response_model=TitleListResponse)
async def get_new(
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Title)
        .options(*TITLE_LOAD_OPTIONS)
        .order_by(Title.created_at.desc())
        .limit(limit)
    )
    titles = result.scalars().all()
    return {"total": len(titles), "items": titles}


@router.get("/recent-chapters")
async def get_recent_chapters(limit: int = Query(50, ge=1, le=200)):
    """Получить последние обновления глав из MangaDex"""
    data = await mangadex_service.get_recent_chapters(limit=limit)
    return data


@router.get("/mangadex/search")
async def search_mangadex(q: str = Query(..., min_length=1)):
    """Поиск через MangaDex API"""
    data = await mangadex_service.search_manga(q)
    return data


@router.get("/infinite")
async def get_catalog_infinite(
    page: int = Query(1, ge=1),
    limit: int = Query(24, ge=1, le=100),
    sort: str = Query("rating", regex="^(rating|created_at|title|year)$"),
):
    """Получить каталог с бесконечной пагинацией (загрузка из MangaDex API)"""
    # Параметры для MangaDex API
    offset = (page - 1) * limit

    order = None
    if sort == "rating":
        order = {"followedCount": "desc"}
    elif sort == "created_at":
        order = {"createdAt": "desc"}
    elif sort == "title":
        order = {"title": "asc"}
    elif sort == "year":
        order = {"year": "desc"}

    data = await mangadex_service.get_manga_list(
        limit=limit,
        offset=offset,
        order=order,
        content_rating=["safe", "suggestive"],
    )

    # Извлекаем тайтлы из ответа MangaDex
    mangas = data.get("data", [])

    # Преобразуем в наш формат
    items = []
    for manga in mangas:
        attributes = manga.get("attributes", {})
        title_dict = attributes.get("title", {})
        title = title_dict.get("ru") or title_dict.get("en") or ""

        # Cover
        cover_url = None
        for rel in manga.get("relationships", []):
            if rel.get("type") == "cover_art":
                file_name = rel.get("attributes", {}).get("fileName")
                manga_id = manga.get("id")
                if file_name and manga_id:
                    cover_url = f"https://uploads.mangadex.org/covers/{manga_id}/{file_name}.256.jpg"
                    break

        items.append({
            "id": 0,  # Локальный ID не важен для отображения
            "mangadex_id": manga.get("id"),
            "title": title,
            "alt_titles": [],
            "description": attributes.get("description", {}).get("ru") or attributes.get("description", {}).get("en"),
            "cover_image": cover_url,
            "status": attributes.get("status"),
            "type": attributes.get("originalLanguage"),
            "rating": 0.0,
            "rating_count": 0,
            "year": attributes.get("year"),
            "is_adult": attributes.get("contentRating", "safe") in ["pornographic", "erotica"],
            "genres": [],
            "authors": [],
        })

    return {
        "total": data.get("total", 0),
        "items": items,
    }


@router.get("/mangadex/{manga_id}")
async def get_mangadex_detail(manga_id: str):
    """Детальная информация из MangaDex"""
    data = await mangadex_service.get_manga_detail(manga_id)
    return data


@router.get("/mangadex/{manga_id}/chapters")
async def get_mangadex_chapters(manga_id: str):
    """Главы из MangaDex"""
    data = await mangadex_service.get_chapters(manga_id, translated_language=["ru"])
    return data


@router.get("/chapter/{chapter_mangadex_id}/pages")
async def get_chapter_pages(chapter_mangadex_id: str):
    """Получить страницы главы из MangaDex at-home server"""
    data = await mangadex_service.get_chapter_pages(chapter_mangadex_id)
    base_url = data.get("baseUrl", "")
    chapter_info = data.get("chapter", {})
    hash_str = chapter_info.get("hash", "")
    data_files = chapter_info.get("data", [])
    pages = [f"{base_url}/data/{hash_str}/{f}" for f in data_files]
    return {
        "pages": pages,
        "total": len(pages),
        "chapter_id": chapter_mangadex_id,
    }


@router.get("/{title_id}", response_model=TitleResponse)
async def get_title(title_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Title).where(Title.id == title_id).options(*TITLE_LOAD_OPTIONS)
    )
    title = result.scalar_one_or_none()
    if not title:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    return title


@router.get("/{title_id}/chapters", response_model=List[ChapterResponse])
async def get_title_chapters(
    title_id: int,
    db: AsyncSession = Depends(get_db),
    language: Annotated[
        Optional[str],
        Query(
            regex=r"^[a-z]{2,3}(?:-[a-z]{2,4})?$",
            description="Язык перевода MangaDex; без параметра возвращаются все языки",
        ),
    ] = None,
):
    """Список глав, отсортированный по номеру (числовой порядок: 1,2,10,100).

    При каждом запросе обновляем главы из MangaDex. Если источник временно
    недоступен, возвращаем последний сохранённый локальный список.
    """
    title_result = await db.execute(select(Title).where(Title.id == title_id))
    title = title_result.scalar_one_or_none()
    if not title:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    try:
        sync = SyncService(db)
        await sync.sync_chapters(title.mangadex_id, title.id)
    except Exception:
        # A failed flush/request may leave the session unusable until rollback.
        await db.rollback()
        logger.warning(
            "MangaDex chapter refresh failed for title_id=%s; serving saved chapters",
            title_id,
            exc_info=True,
        )

    chapter_query = select(Chapter).where(Chapter.title_id == title_id)
    if language:
        chapter_query = chapter_query.where(Chapter.language == language)
    result = await db.execute(chapter_query.order_by(Chapter.chapter_number))
    chapters = result.scalars().all()

    def sort_key(ch: Chapter):
        num_str = (ch.chapter_number or "").strip()
        match = re.match(r"^(\d+)", num_str)
        if match:
            return (0, int(match.group(1)), num_str)
        return (1, 0, num_str)

    sorted_chapters = sorted(chapters, key=sort_key)
    return sorted_chapters


@router.post("/{title_id}/chapters/sync")
async def sync_title_chapters(title_id: int, db: AsyncSession = Depends(get_db)):
    """Синхронизировать главы тайтла из MangaDex"""
    result = await db.execute(select(Title).where(Title.id == title_id))
    title = result.scalar_one_or_none()
    if not title:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    sync = SyncService(db)
    count = await sync.sync_chapters(title.mangadex_id, title.id)
    return {"synced_chapters": count, "total_chapters": await db.scalar(
        select(func.count(Chapter.id)).where(Chapter.title_id == title_id)
    )}
