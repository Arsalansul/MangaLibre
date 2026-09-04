import logging
import re
from datetime import datetime, timezone
import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, cast, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import selectinload
from typing import Annotated, Optional, List

from app.database.session import async_session, get_db
from app.models.models import Title, Genre, Author, Chapter, LogicalChapter, SourceRelease, TitleRelation
from app.schemas.schemas import ChapterSourceResponse, RelatedTitleListResponse, TitleResponse, TitleListResponse, TitleSourceResponse, ChapterResponse, TitleUpdate
from app.services.mangadex_service import mangadex_service
from app.services.chapter_providers import ChapterProvider, ProviderCapabilities, chapter_provider_registry
from app.core.config import get_settings
from app.services.redis_lock import redis_lock_manager
from app.services.sync_service import SyncService

router = APIRouter()
settings = get_settings()
logger = logging.getLogger(__name__)

# Общие опции для загрузки связей тайтла (нужны схемам TitleResponse/TitleListResponse)
TITLE_LOAD_OPTIONS = (selectinload(Title.genres), selectinload(Title.authors))
RELATED_PRIORITY = {name: index for index, name in enumerate((
    "sequel", "prequel", "main_story", "spin_off", "side_story",
    "adaptation", "based_on", "doujinshi",
))}


def _registered_provider(source_key: str) -> Optional[ChapterProvider]:
    """The provider owning a release, or None once it is gone from the build."""
    try:
        return chapter_provider_registry.get(source_key)
    except LookupError:
        return None


def _registered_capabilities(source_key: str) -> Optional[ProviderCapabilities]:
    """Capabilities of the provider owning a release, or None once it is gone.

    Releases outlive the source that produced them: dropping a provider from the
    build leaves its rows behind. Such a release cannot be served — nothing can
    fetch its pages — and its stored source URL is not a fallback, because
    handing it to the reader would keep redirecting readers to a site we
    deliberately stopped using.
    """
    provider = _registered_provider(source_key)
    return provider.capabilities if provider is not None else None


def _redirect_url(release: SourceRelease, capabilities: ProviderCapabilities) -> Optional[str]:
    """Return an external link only when the release is unreadable in our reader.

    The frontend treats any `external_url` as "open the source in a new tab", so
    it must stay empty whenever `/release/{id}/pages` can serve the chapter.
    MangaDex records a publisher URL (MangaPlus) for chapters it hosts no pages
    for, while a proxied source such as Nyora keeps the source URL purely as its
    identifier — deciding per release keeps both correct without a re-sync.
    """
    if not release.external_url or not release.pages_count:
        return release.external_url
    if capabilities.provides_pages and (capabilities.allows_embedding or capabilities.allows_proxying):
        return None
    return release.external_url


async def _refresh_and_import_relations(title_id: int, mangadex_id: str) -> None:
    """Refresh relation metadata and import a bounded set of missing targets."""
    try:
        async with redis_lock_manager.lock(f"title-relations:{title_id}", ttl=300) as acquired:
            if not acquired:
                return
            async with async_session() as db:
                payload = await mangadex_service.get_manga_detail(mangadex_id)
                source_data = payload.get("data")
                if isinstance(source_data, dict):
                    refreshed_source = await SyncService(db).sync_manga(source_data)
                    refreshed_source.relations_refreshed_at = datetime.now(timezone.utc)
                    await db.commit()

                missing_ids = (await db.execute(
                    select(TitleRelation.related_mangadex_id)
                    .outerjoin(Title, Title.mangadex_id == TitleRelation.related_mangadex_id)
                    .where(
                        TitleRelation.title_id == title_id,
                        Title.id.is_(None),
                        TitleRelation.target_unavailable.is_(False),
                    )
                    .distinct()
                    .limit(16)
                )).scalars().all()
                for related_id in missing_ids:
                    try:
                        related_payload = await mangadex_service.get_manga_detail(related_id)
                        related_data = related_payload.get("data")
                        if isinstance(related_data, dict):
                            await SyncService(db).sync_manga(related_data)
                            await db.commit()
                    except httpx.HTTPStatusError as exc:
                        await db.rollback()
                        if exc.response.status_code in {404, 410}:
                            relations = (await db.execute(select(TitleRelation).where(
                                TitleRelation.related_mangadex_id == related_id,
                            ))).scalars().all()
                            for relation in relations:
                                relation.target_unavailable = True
                            await db.commit()
                            logger.info("Marked unavailable MangaDex relation target %s", related_id)
                        else:
                            logger.warning("Related title import failed for mangadex_id=%s", related_id, exc_info=True)
                    except Exception:
                        await db.rollback()
                        logger.warning("Related title import failed for mangadex_id=%s", related_id, exc_info=True)
    except Exception:
        logger.warning("Relation refresh failed for title_id=%s", title_id, exc_info=True)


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
        # Keep this filter to the titles whose chapter page can actually show
        # the language, rather than the ones MangaDex says exist in it.
        # `availableTranslatedLanguages` describes MangaDex's catalogue, not
        # ours, and filtering on the copy of it advertised thousands of Russian
        # titles whose chapter list then had no Russian tab at all -- the filter
        # promising a language nothing downstream could serve.
        #
        # So ask the same two places `get_title_chapters` reads, restricted to
        # the sources still in the build for the reason it discards their
        # releases: a retired source's rows cannot be served, so a language only
        # they carry is not on offer. Written as `IN (subquery)` rather than a
        # correlated EXISTS on purpose -- that lets Postgres gather the few
        # matching titles and probe the primary key, where the correlated form
        # walks the whole catalogue.
        readable_titles = select(LogicalChapter.title_id).join(
            SourceRelease, SourceRelease.logical_chapter_id == LogicalChapter.id
        ).where(
            SourceRelease.language == requested_chapter_language,
            SourceRelease.is_available.is_(True),
            SourceRelease.source_key.in_(chapter_provider_registry.keys()),
        ).union(
            # The pre-`source_releases` rows `get_title_chapters` still falls
            # back to when a title has no readable release at all.
            select(Chapter.title_id).where(Chapter.language == requested_chapter_language)
        )
        filters.append(Title.id.in_(readable_titles))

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
        .where(Title.is_adult.is_(False))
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
    """Получить страницы главы через активный источник."""
    provider = chapter_provider_registry.get(settings.CHAPTER_PROVIDER)
    chapter_pages = await provider.get_pages(chapter_mangadex_id)
    pages = list(chapter_pages.pages)
    return {
        "pages": pages,
        "total": len(pages),
        "chapter_id": chapter_mangadex_id,
    }


@router.get("/release/{release_id}/pages")
async def get_source_release_pages(release_id: int, db: AsyncSession = Depends(get_db)):
    """Get pages through the provider that owns this stored source release."""
    release = await db.scalar(
        select(SourceRelease).where(
            SourceRelease.id == release_id,
            SourceRelease.is_available.is_(True),
        )
    )
    if release is None:
        raise HTTPException(status_code=404, detail="Глава не найдена")

    try:
        provider = chapter_provider_registry.get(release.source_key)
    except LookupError as exc:
        # Stored by a source this build no longer registers: nothing can read it.
        raise HTTPException(status_code=404, detail="Глава не найдена") from exc
    chapter_pages = await provider.get_pages(release.source_chapter_id)
    pages = list(chapter_pages.pages)
    return {"pages": pages, "total": len(pages), "chapter_id": str(release.id)}


@router.get("/{title_id}/related", response_model=RelatedTitleListResponse)
async def get_related_titles(
    title_id: int,
    background_tasks: BackgroundTasks,
    limit: int = Query(8, ge=1, le=24),
    db: AsyncSession = Depends(get_db),
):
    source = await db.scalar(select(Title).where(Title.id == title_id))
    if source is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    rows = (await db.execute(
        select(TitleRelation, Title)
        .join(Title, Title.mangadex_id == TitleRelation.related_mangadex_id)
        .where(TitleRelation.title_id == title_id, Title.id != title_id)
        .options(*TITLE_LOAD_OPTIONS)
    )).all()
    missing_count = await db.scalar(
        select(func.count(func.distinct(TitleRelation.related_mangadex_id)))
        .outerjoin(Title, Title.mangadex_id == TitleRelation.related_mangadex_id)
        .where(
            TitleRelation.title_id == title_id,
            Title.id.is_(None),
            TitleRelation.target_unavailable.is_(False),
        )
    ) or 0
    # Defensive deduplication keeps one card if MangaDex reports more than one
    # relation label for the same work.
    rows.sort(key=lambda row: (RELATED_PRIORITY.get(row[0].relation_type, 99), -float(row[1].rating or 0), row[1].id))
    unique = []
    seen_title_ids = set()
    for relation, title in rows:
        if title.id in seen_title_ids:
            continue
        seen_title_ids.add(title.id)
        unique.append({"relation_type": relation.relation_type, "title": title})

    refresh_pending = source.relations_refreshed_at is None or missing_count > 0
    # A normal refresh still runs for locally complete data, but polling is only
    # requested while the initial relation discovery/import is unfinished.
    background_tasks.add_task(_refresh_and_import_relations, source.id, source.mangadex_id)
    return {
        "total": len(unique),
        "items": unique[:limit],
        "refresh_pending": refresh_pending,
        "retry_after_ms": 1500 if refresh_pending else None,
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
    for_chapter: Annotated[
        Optional[int],
        Query(
            description="Отдать источник, которому принадлежит эта глава, а не выбранный по покрытию",
        ),
    ] = None,
    source: Annotated[
        Optional[str],
        Query(description="Отдать главы этого источника вместо выбранного по покрытию"),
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
        await sync.sync_title_chapters(title.id)
    except Exception:
        # A failed flush/request may leave the session unusable until rollback.
        await db.rollback()
        logger.warning(
            "MangaDex chapter refresh failed for title_id=%s; serving saved chapters",
            title_id,
            exc_info=True,
        )

    release_query = (
        select(SourceRelease, LogicalChapter)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .where(
            LogicalChapter.title_id == title_id,
            SourceRelease.is_available.is_(True),
        )
    )
    if language:
        release_query = release_query.where(SourceRelease.language == language)
    # Discard releases left behind by a retired source before anything else: a
    # source with hundreds of stored chapters would otherwise still win the
    # coverage vote below and hide the sources we do serve.
    readable_rows = [
        (release, logical, capabilities)
        for release, logical in (await db.execute(release_query)).all()
        if (capabilities := _registered_capabilities(release.source_key)) is not None
    ]

    # A work can have several providers for the same language. Choose the one
    # with the greatest unique logical-chapter coverage, so a manually synced
    # source augments MangaDex instead of being hidden by legacy rows.
    coverage: dict[tuple[str, str], set[int]] = {}
    for release, logical, _ in readable_rows:
        coverage.setdefault((release.language, release.source_key), set()).add(logical.id)
    preferred_source: dict[str, str] = {}
    for (release_language, source_key), logical_ids in coverage.items():
        previous = preferred_source.get(release_language)
        if previous is None or len(logical_ids) > len(coverage[(release_language, previous)]):
            preferred_source[release_language] = source_key

    # A reader arriving on a chapter has already chosen its source, whether by
    # picking one or by following a saved link. Honour that choice over the vote,
    # or the chapter they asked for would be missing from its own chapter list.
    if for_chapter is not None:
        for release, _, _ in readable_rows:
            if (release.legacy_chapter_id or -release.id) == for_chapter:
                preferred_source[release.language] = release.source_key
                break

    # An explicit pick from the title page wins over both. It only applies to the
    # languages that source actually publishes in, so asking for an English-only
    # source does not empty the Russian tab.
    if source is not None:
        for release_language in list(preferred_source):
            if (release_language, source) in coverage:
                preferred_source[release_language] = source

    chapters = []
    for release, logical, capabilities in readable_rows:
        if preferred_source.get(release.language) != release.source_key:
            continue
        chapters.append(ChapterResponse(
            # Negative values let the existing route keep a numeric ID for a
            # source-only release while avoiding collisions with legacy rows.
            id=release.legacy_chapter_id or -release.id,
            mangadex_id=release.source_chapter_id,
            title_id=title_id,
            chapter_number=logical.chapter_number,
            name=release.name,
            volume_number=logical.volume_number or None,
            translator=release.translator,
            language=release.language,
            pages_count=release.pages_count,
            external_url=_redirect_url(release, capabilities),
            release_id=release.id,
            source_key=release.source_key,
            legacy_chapter_id=release.legacy_chapter_id,
            logical_chapter_id=logical.id,
        ))

    # Compatibility for databases not yet backfilled into source_releases.
    if not chapters:
        chapter_query = select(Chapter).where(Chapter.title_id == title_id)
        if language:
            chapter_query = chapter_query.where(Chapter.language == language)
        chapters = (await db.execute(chapter_query.order_by(Chapter.chapter_number))).scalars().all()

    def sort_key(ch: ChapterResponse | Chapter):
        num_str = (ch.chapter_number or "").strip()
        match = re.match(r"^(\d+)", num_str)
        if match:
            return (0, int(match.group(1)), num_str)
        return (1, 0, num_str)

    sorted_chapters = sorted(chapters, key=sort_key)
    return sorted_chapters


@router.get(
    "/{title_id}/chapters/{chapter_id}/sources",
    response_model=List[ChapterSourceResponse],
)
async def get_chapter_sources(
    title_id: int,
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Every source that published the same chapter, for the reader's picker.

    Answers "who else has this chapter", not "which sources exist": a source
    that never released it has nothing to switch to and is left out. Each row
    already carries the chapter ID to navigate to, so choosing one costs no
    further lookup.
    """
    current = await db.scalar(
        select(SourceRelease)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .where(
            LogicalChapter.title_id == title_id,
            SourceRelease.legacy_chapter_id == chapter_id
            if chapter_id > 0
            else SourceRelease.id == -chapter_id,
        )
    )
    if current is None:
        raise HTTPException(status_code=404, detail="Глава не найдена")

    siblings = (await db.execute(
        select(SourceRelease).where(
            SourceRelease.logical_chapter_id == current.logical_chapter_id,
            SourceRelease.is_available.is_(True),
        )
    )).scalars().all()

    # A site can publish the same chapter more than once — MangaDex carries one
    # release per translation group. The group tells those apart, so keep one row
    # per (source, group) and drop the rest: two options a reader cannot
    # distinguish are worse than one, and the picker showed the same site three
    # times over. Rows that actually open in our reader win over a link out.
    best: dict[tuple[str, str, Optional[str]], ChapterSourceResponse] = {}
    for release in siblings:
        provider = _registered_provider(release.source_key)
        if provider is None:
            continue
        source = ChapterSourceResponse(
            chapter_id=release.legacy_chapter_id or -release.id,
            source_key=release.source_key,
            source_name=provider.name,
            language=release.language,
            name=release.name,
            translator=release.translator,
            pages_count=release.pages_count,
            external_url=_redirect_url(release, provider.capabilities),
        )
        rank = (source.external_url is None, source.pages_count)
        previous = best.get((release.language, release.source_key, release.translator))
        if previous is None or rank > (previous.external_url is None, previous.pages_count):
            best[(release.language, release.source_key, release.translator)] = source

    return sorted(
        best.values(),
        key=lambda source: (source.language, source.source_name.casefold(), (source.translator or "").casefold()),
    )


@router.get("/{title_id}/sources", response_model=List[TitleSourceResponse])
async def get_title_sources(title_id: int, db: AsyncSession = Depends(get_db)):
    """Every source publishing the title, so the chapter list can offer a choice.

    The chapter list itself shows one source per language — whichever covers the
    title best — which leaves the others invisible unless something names them.
    Counting the logical chapters rather than the releases keeps the number
    comparable between sources that split or merge chapters differently.
    """
    rows = (await db.execute(
        select(SourceRelease.source_key, SourceRelease.language, SourceRelease.logical_chapter_id)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .where(LogicalChapter.title_id == title_id, SourceRelease.is_available.is_(True))
    )).all()

    coverage: dict[tuple[str, str], set[int]] = {}
    for source_key, language, logical_chapter_id in rows:
        coverage.setdefault((source_key, language), set()).add(logical_chapter_id)

    sources = []
    for (source_key, language), logical_ids in coverage.items():
        provider = _registered_provider(source_key)
        if provider is None:
            continue
        sources.append(TitleSourceResponse(
            source_key=source_key,
            source_name=provider.name,
            language=language,
            chapters_count=len(logical_ids),
        ))
    return sorted(sources, key=lambda source: (source.language, -source.chapters_count, source.source_name.casefold()))


@router.post("/{title_id}/chapters/sync")
async def sync_title_chapters(title_id: int, db: AsyncSession = Depends(get_db)):
    """Синхронизировать главы тайтла через активный источник."""
    result = await db.execute(select(Title).where(Title.id == title_id))
    title = result.scalar_one_or_none()
    if not title:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    sync = SyncService(db)
    try:
        count = await sync.sync_title_chapters(title.id)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"synced_chapters": count, "total_chapters": await db.scalar(
        select(func.count(Chapter.id)).where(Chapter.title_id == title_id)
    )}
