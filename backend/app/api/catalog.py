from app.services.content_moderation import public_title_clause
import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone
import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, cast, Integer
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import selectinload
from typing import Annotated, Optional, List

from app.database.session import async_session, background_session, get_db
from app.models.models import Title, Genre, TitleGenre, Author, Chapter, LogicalChapter, SourceRelease, SourceTitleMapping, Team, TitleRelation, is_local_title
from app.schemas.schemas import ChapterSourceResponse, RelatedTitleListResponse, SitemapTitleResponse, TitleResponse, TitleListResponse, TitleSourceResponse, TitleTeamResponse, ChapterResponse, TitleUpdate
from app.services.mangadex_service import mangadex_service
from app.services.chapter_listing import (
    chapter_sort_key,
    readable_title_clause,
    redirect_url,
    registered_capabilities,
    registered_provider,
    stored_title_chapters,
    translation_key,
)
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_refresh import (
    refresh_title_sources,
    upstream_source_family,
)
from app.services.catalog_cache import catalog_cache
from app.services.cover_urls import public_cover_url, upstream_cover_url
from app.services.genres import resolve_filter_slugs
from app.services.home_shelves import NEW, POPULAR, ShelfSpec, cached_shelf_ids, warm_home_shelves
from app.services.storage import StorageBackend, absolute_media_url, get_storage
from app.core.config import get_settings
from app.services.page_cache import page_list_cache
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


async def _refresh_and_import_relations(title_id: int, mangadex_id: str) -> None:
    """Refresh relation metadata and import a bounded set of missing targets."""
    # A title a team brought in has no upstream row to read: asking MangaDex for
    # its synthetic id would 404 on every request for its similar-titles rail.
    if is_local_title(mangadex_id):
        return
    try:
        async with redis_lock_manager.lock(f"title-relations:{title_id}", ttl=300) as acquired:
            if not acquired:
                return
            async with background_session() as db:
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
    genre: Annotated[list[str], Query()] = [],
    tag: Annotated[list[str], Query()] = [],
    exclude_genre: Annotated[list[str], Query()] = [],
    exclude_tag: Annotated[list[str], Query()] = [],
    match: str = Query(
        "all",
        pattern="^(all|any)$",
        description="How several selected genres and tags combine",
    ),
    year: Optional[int] = Query(None, ge=1900, le=2100),
    age: Optional[str] = Query(None, pattern="^(safe|adult)$", deprecated=True),
    min_rating: Optional[float] = Query(None, ge=0, le=10),
    min_rating_count: Optional[int] = Query(None, ge=0),
    min_chapters: Optional[int] = Query(None, ge=0),
    chapter_language: Optional[str] = Query(
        None,
        pattern="^(ru|en|ja|ko|zh)$",
        description="Filter by languages with available chapters",
    ),
    title_language: Optional[str] = Query(None, pattern="^(ru|en|ja|ko|zh)$"),
    sort: str = Query("rating", pattern="^(rating|created_at|title|year)$"),
    order: Optional[str] = Query(None, pattern="^(asc|desc)$"),
    db: AsyncSession = Depends(get_db),
):
    offset = (page - 1) * limit

    query = select(Title)
    count_query = select(func.count(Title.id))

    # Public discovery is one catalogue. Restricted ratings are never made
    # discoverable by a query-string switch; `age` remains accepted only so an
    # old bookmark does not fail validation during the rollout.
    filters = [
        public_title_clause(),
        readable_title_clause(Title.chapter_counts_by_language),
    ]
    if type:
        filters.append(Title.type == type)
    if status:
        filters.append(Title.status == status)
    if year:
        filters.append(Title.year == year)
    # Two controls, one vocabulary table, so the two parameters resolve the
    # same way and then combine as one set: a reader picking two genres and a
    # tag is asking one question about three labels, not two questions.
    genre_ids, genre_slugs = await resolve_filter_slugs(db, genre)
    tag_ids, tag_slugs = await resolve_filter_slugs(db, tag)
    exclude_genre_ids, exclude_genre_slugs = await resolve_filter_slugs(db, exclude_genre)
    exclude_tag_ids, exclude_tag_slugs = await resolve_filter_slugs(db, exclude_tag)
    selected_ids = list(dict.fromkeys(genre_ids + tag_ids))
    excluded_ids = list(dict.fromkeys(exclude_genre_ids + exclude_tag_ids))

    if selected_ids:
        wanted = select(TitleGenre.title_id).where(TitleGenre.genre_id.in_(selected_ids))
        if match == "all" and len(selected_ids) > 1:
            # One grouped pass rather than a predicate per label: the median
            # title carries four genres, so an AND of three is already thin and
            # the planner should see the whole condition at once.
            wanted = wanted.group_by(TitleGenre.title_id).having(
                func.count() == len(selected_ids)
            )
        filters.append(Title.id.in_(wanted))
    if excluded_ids:
        # Exclusion is absolute in either mode. "Any of these, but never that"
        # is the request; a mode that softened it would make the control a
        # suggestion, which is not what an exclude button reads as anywhere.
        filters.append(Title.id.notin_(
            select(TitleGenre.title_id).where(TitleGenre.genre_id.in_(excluded_ids))
        ))
    if min_rating is not None:
        filters.append(Title.rating >= min_rating)
    if min_rating_count is not None:
        filters.append(Title.rating_count >= min_rating_count)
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
        # Keep this filter to languages our own providers can serve, rather
        # than the ones MangaDex merely says exist in its wider catalogue.
        # `availableTranslatedLanguages` describes MangaDex's catalogue, not
        # ours, and filtering on the copy of it advertised thousands of Russian
        # titles whose chapter list then had no Russian tab at all -- the filter
        # promising a language nothing downstream could serve. A confirmed
        # mapping to a registered single-language provider is sufficient even
        # before its chapters are fetched: MWX deliberately loads those lazily
        # when a reader opens the title, and opening a card must not change
        # whether that same card belongs in the catalogue language filter.
        #
        # So ask the same two places `get_title_chapters` reads, restricted to
        # the sources still in the build for the reason it discards their
        # releases: a retired source's rows cannot be served, so a language only
        # they carry is not on offer. Written as `IN (subquery)` rather than a
        # correlated EXISTS on purpose -- that lets Postgres gather the few
        # matching titles and probe the primary key, where the correlated form
        # walks the whole catalogue.
        mapped_language_sources = tuple(
            source_key for source_key in chapter_provider_registry.keys()
            if (
                (provider := chapter_provider_registry.get(source_key)).capabilities.provides_pages
                and provider.capabilities.supported_languages == frozenset({requested_chapter_language})
            )
        )
        readable_titles = select(LogicalChapter.title_id).join(
            SourceRelease, SourceRelease.logical_chapter_id == LogicalChapter.id
        ).where(
            SourceRelease.language == requested_chapter_language,
            SourceRelease.is_available.is_(True),
            SourceRelease.source_key.in_(chapter_provider_registry.keys()),
        ).union(
            # The pre-`source_releases` rows `get_title_chapters` still falls
            # back to when a title has no readable release at all.
            select(Chapter.title_id).where(Chapter.language == requested_chapter_language),
            select(SourceTitleMapping.title_id).where(
                SourceTitleMapping.confirmed.is_(True),
                SourceTitleMapping.source_key.in_(mapped_language_sources),
            ),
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
    chosen_order = sort_column.asc() if sort_order == "asc" else sort_column.desc()

    if match == "any" and len(selected_ids) > 1:
        # Under "any", a title carrying four of the selected labels and one
        # carrying a single label are both results, and the reader did not ask
        # for them in rating order -- they asked which of them fits best. The
        # chosen sort stays, one step down, to order titles that fit equally.
        matches = (
            select(
                TitleGenre.title_id.label("title_id"),
                func.count().label("matches"),
            )
            .where(TitleGenre.genre_id.in_(selected_ids))
            .group_by(TitleGenre.title_id)
            .subquery()
        )
        query = query.join(matches, matches.c.title_id == Title.id)
        query = query.order_by(matches.c.matches.desc(), chosen_order, Title.id.asc())
    else:
        query = query.order_by(chosen_order, Title.id.asc())

    query = query.offset(offset).limit(limit)
    query = query.options(*TITLE_LOAD_OPTIONS)
    result = await db.execute(query)
    titles = result.scalars().all()

    # The total cannot change between pages of one infinite scroll, and it is
    # the expensive half of the request: counting a genre filter walks the
    # join table. It is also what the filter form's live count asks for on
    # its own, once per pick, before the reader has applied anything.
    async def count_titles() -> int:
        return (await db.execute(count_query)).scalar() or 0

    signature = hashlib.sha1(json.dumps([
        type, status, year, age, min_rating, min_rating_count, min_chapters,
        requested_chapter_language, sorted(selected_ids), sorted(excluded_ids), match,
    ], default=str).encode()).hexdigest()[:16]
    total = await catalog_cache.get_or_compute(
        "total:v2:" + signature, settings.CATALOG_COUNT_CACHE_TTL, count_titles
    )

    return {
        "total": total,
        "items": titles,
        "applied": {
            "genre": genre_slugs,
            "tag": tag_slugs,
            "exclude_genre": exclude_genre_slugs,
            "exclude_tag": exclude_tag_slugs,
            "match": match,
        },
    }


@router.get("/genres")
async def get_genres(db: AsyncSession = Depends(get_db)):
    """Словарь каталога: обе половины, оба языка, с числом тайтлов.

    `kind` is what splits the Genre control from the Tag one -- they read the
    same table and, before it existed, offered the same list. Both names ship
    on every row because the reader's language lives in localStorage and the
    catalogue renders on the server, so the choice can only be made in the
    browser, after the labels have already arrived.
    """

    async def vocabulary() -> list[dict]:
        counts = (
            select(TitleGenre.genre_id.label("genre_id"), func.count().label("titles"))
            .join(Title, Title.id == TitleGenre.title_id)
            .where(public_title_clause())
            .group_by(TitleGenre.genre_id)
            .subquery()
        )
        rows = await db.execute(
            select(Genre, func.coalesce(counts.c.titles, 0))
            .outerjoin(counts, counts.c.genre_id == Genre.id)
            .order_by(Genre.name.asc())
        )
        return [
            {
                "id": item.id,
                "slug": item.slug,
                "kind": item.kind,
                # `name` is the spelling that founded the row, kept for clients
                # written before the table had a column per language.
                "name": item.name,
                "name_ru": item.name_ru or item.name,
                "name_en": item.name_en or item.name,
                "count": count,
            }
            for item, count in rows
            if count > 0
        ]

    return await catalog_cache.get_or_compute(
        "vocabulary:v2", settings.CATALOG_VOCABULARY_CACHE_TTL, vocabulary
    )


@router.get("/popular", response_model=TitleListResponse)
async def get_popular(
    background_tasks: BackgroundTasks,
    limit: int = Query(10, ge=1, le=10),
    db: AsyncSession = Depends(get_db),
):
    titles = await _home_shelf(db, POPULAR, limit, background_tasks)
    return {"total": len(titles), "items": titles}


@router.get("/new", response_model=TitleListResponse)
async def get_new(
    background_tasks: BackgroundTasks,
    limit: int = Query(12, ge=1, le=12),
    db: AsyncSession = Depends(get_db),
):
    titles = await _home_shelf(db, NEW, limit, background_tasks)
    return {"total": len(titles), "items": titles}


async def _home_shelf(
    db: AsyncSession,
    spec: ShelfSpec,
    limit: int,
    background_tasks: BackgroundTasks,
) -> list[Title]:
    cache_available, cached_ids = await cached_shelf_ids(spec, limit)
    if cached_ids is not None:
        result = await db.execute(
            select(Title)
            .where(
                Title.id.in_(cached_ids),
                public_title_clause(),
                Title.cover_image.isnot(None),
                func.length(func.trim(Title.cover_image)) > 0,
            )
            .options(*TITLE_LOAD_OPTIONS)
        )
        by_id = {title.id: title for title in result.scalars().all()}
        return [by_id[title_id] for title_id in cached_ids if title_id in by_id]

    if cache_available:
        background_tasks.add_task(warm_home_shelves)

    # Redis loss is not a reason to make a reader rebuild discovery. This is
    # the pre-filter shelf query: it may briefly include an empty title, which
    # is preferable to putting chapter-table work back on the request path.
    result = await db.execute(
        select(Title)
        .where(
            public_title_clause(),
            Title.cover_image.isnot(None),
            func.length(func.trim(Title.cover_image)) > 0,
        )
        .options(*TITLE_LOAD_OPTIONS)
        .order_by(spec.order_column.desc(), Title.id.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


@router.get("/sitemap", response_model=list[SitemapTitleResponse])
async def get_sitemap_titles(
    offset: int = Query(0, ge=0),
    limit: int = Query(45_000, ge=1, le=45_000),
    db: AsyncSession = Depends(get_db),
):
    """Return only stable public identifiers and trustworthy modification dates."""
    rows = await db.execute(
        select(Title.id, Title.updated_at)
        .where(
            public_title_clause(),
            readable_title_clause(Title.chapter_counts_by_language),
            func.length(func.trim(Title.title)) > 0,
        )
        .order_by(Title.id.asc())
        .offset(offset)
        .limit(limit)
    )
    return [
        SitemapTitleResponse(id=title_id, updated_at=updated_at)
        for title_id, updated_at in rows.all()
    ]


@router.get("/sitemap-count")
async def get_sitemap_title_count(db: AsyncSession = Depends(get_db)):
    """Count exactly the title rows emitted by the paginated sitemap API."""
    async def count_titles() -> int:
        return (await db.execute(
            select(func.count(Title.id)).where(
                public_title_clause(),
                readable_title_clause(Title.chapter_counts_by_language),
                func.length(func.trim(Title.title)) > 0,
            )
        )).scalar() or 0

    total = await catalog_cache.get_or_compute(
        "sitemap:readable-count:v1",
        settings.CATALOG_COUNT_CACHE_TTL,
        count_titles,
    )
    return {"total": total}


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
    sort: str = Query("rating", pattern="^(rating|created_at|title|year)$"),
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
        content_rating=["safe"],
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
                    cover_url = upstream_cover_url(manga_id, f"{file_name}.256.jpg")
                    break

        items.append({
            "id": 0,  # Локальный ID не важен для отображения
            "mangadex_id": manga.get("id"),
            "title": title,
            "alt_titles": [],
            "description": attributes.get("description", {}).get("ru") or attributes.get("description", {}).get("en"),
            # No response_model here, so the cover has to be made browser-facing
            # by hand -- TitleResponse's validator never sees these dicts.
            "cover_image": public_cover_url(cover_url),
            "status": attributes.get("status"),
            "type": attributes.get("originalLanguage"),
            "rating": 0.0,
            "rating_count": 0,
            "year": attributes.get("year"),
            "content_rating": "safe",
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


async def _legacy_chapter_is_public(chapter_mangadex_id: str) -> bool:
    """Keep direct legacy reader URLs from bypassing title visibility."""
    async with async_session() as db:
        visible = await db.scalar(
            select(Chapter.id)
            .join(Title, Title.id == Chapter.title_id)
            .where(
                Chapter.mangadex_id == chapter_mangadex_id,
                public_title_clause(),
            )
        )
    return visible is not None


@router.get("/chapter/{chapter_mangadex_id}/pages")
async def get_chapter_pages(chapter_mangadex_id: str):
    """Получить страницы главы через активный источник."""
    if not await _legacy_chapter_is_public(chapter_mangadex_id):
        raise HTTPException(status_code=404, detail="Глава не найдена")
    try:
        provider = chapter_provider_registry.get(settings.CHAPTER_PROVIDER)
    except LookupError as exc:
        # Unlike the release route below, this key is a setting and not a stored
        # row: nothing is missing, the deployment is wrong, and every reader on
        # the site is getting it at once. So the log carries both halves of the
        # diagnosis -- the name of the setting, and, through the exception, the
        # keys the registry does have: you wrote `mangadx`, the build has
        # `mangadex`.
        logger.error(
            "CHAPTER_PROVIDER=%r is not a registered chapter provider",
            settings.CHAPTER_PROVIDER,
            exc_info=True,
        )
        raise HTTPException(
            status_code=503, detail="Источник страниц временно недоступен"
        ) from exc
    try:
        # Twelve, the same as the release route below. Both are awaited while
        # the reader page is server rendered, so an unbounded call here is not
        # a failed background request, it is a tab that stays blank.
        #
        # What it bounds on the default provider: `mangadex_service` makes
        # three attempts at a 30 second per-phase timeout and backs off between
        # them, so a source that accepts the connection and then stalls costs
        # 90 seconds, or 150 behind a `Retry-After`, and a source that trickles
        # under the per-phase timeout costs no bound at all.
        #
        # What breaks if it is tuned down: those twelve seconds include time
        # spent queued on that service's four slots, because the backoff sleeps
        # while holding one. Shorten this and readers merely standing behind a
        # throttled request start getting 502s that are nobody's fault.
        chapter_pages = await asyncio.wait_for(
            page_list_cache.get_or_fetch(
                provider.key,
                chapter_mangadex_id,
                lambda: provider.get_pages(chapter_mangadex_id),
            ),
            timeout=12,
        )
    except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError) as exc:
        logger.warning("Chapter page provider failed for chapter_id=%s source=%s",
                       chapter_mangadex_id, provider.key, exc_info=True)
        raise HTTPException(
            status_code=502, detail="Источник страниц временно недоступен"
        ) from exc
    pages = list(chapter_pages.pages)
    return {
        "pages": pages,
        "total": len(pages),
        "chapter_id": chapter_mangadex_id,
    }


@router.get("/release/{release_id}/pages")
async def get_source_release_pages(release_id: int):
    """Get pages through the provider that owns this stored source release.

    No `Depends(get_db)` on purpose. The database answers one question here and
    is then done, while the rest of the request is spent waiting on somebody
    else's website -- and a request-scoped session holds its pooled connection
    until the handler returns. That is the very thing app/database/session.py
    splits the pools to prevent, except the request pool has no smaller half to
    absorb it: readers on a source that had stopped answering emptied all
    thirty slots, and the readers behind them were handed a pool timeout
    instead of a chapter. Read, close, then go out to the network.
    """
    async with async_session() as db:
        row = (await db.execute(
            select(SourceRelease.source_key, SourceRelease.source_chapter_id)
            .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
            .join(Title, Title.id == LogicalChapter.title_id)
            .where(
                SourceRelease.id == release_id,
                SourceRelease.is_available.is_(True),
                public_title_clause(),
            )
        )).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Глава не найдена")
    source_key, source_chapter_id = row

    try:
        provider = chapter_provider_registry.get(source_key)
    except LookupError as exc:
        # Stored by a source this build no longer registers: nothing can read it.
        raise HTTPException(status_code=404, detail="Глава не найдена") from exc
    try:
        # Without a bound, a source that has stopped answering keeps the reader
        # on a blank page for as long as its own client allows -- thirty seconds
        # per upstream request, and a page list costs more than one. Twelve is
        # what app/api/search.py already gives an external call.
        chapter_pages = await asyncio.wait_for(
            page_list_cache.get_or_fetch(
                source_key,
                source_chapter_id,
                lambda: provider.get_pages(source_chapter_id),
            ),
            timeout=12,
        )
    except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError) as exc:
        logger.warning("Chapter page provider failed for release_id=%s source=%s",
                       release_id, source_key, exc_info=True)
        raise HTTPException(status_code=502, detail="Источник страниц временно недоступен") from exc
    pages = list(chapter_pages.pages)
    return {"pages": pages, "total": len(pages), "chapter_id": str(release_id)}


@router.get("/{title_id}/related", response_model=RelatedTitleListResponse)
async def get_related_titles(
    title_id: int,
    background_tasks: BackgroundTasks,
    limit: int = Query(8, ge=1, le=24),
    db: AsyncSession = Depends(get_db),
):
    source = await db.scalar(select(Title).where(
        Title.id == title_id,
        public_title_clause(),
    ))
    if source is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    rows = (await db.execute(
        select(TitleRelation, Title)
        .join(Title, Title.mangadex_id == TitleRelation.related_mangadex_id)
        .where(
            TitleRelation.title_id == title_id,
            Title.id != title_id,
            public_title_clause(),
        )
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
        select(Title).where(
            Title.id == title_id,
            public_title_clause(),
        ).options(*TITLE_LOAD_OPTIONS)
    )
    title = result.scalar_one_or_none()
    if not title:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    return title


@router.get("/{title_id}/chapters", response_model=List[ChapterResponse])
async def get_title_chapters(
    title_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    language: Annotated[
        Optional[str],
        Query(
            pattern=r"^[a-z]{2,3}(?:-[a-z]{2,4})?$",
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

    The saved list is the answer; the provider is asked for more afterwards.
    Refreshing first made every open of a title page wait on a site we do not
    control -- and when it is unreachable, wait through the retries too, which
    is seconds. The reader gains nothing from that wait: chapters that arrive
    during it were not what they came to read.
    """
    title_result = await db.execute(select(Title).where(
        Title.id == title_id,
        public_title_clause(),
    ))
    title = title_result.scalar_one_or_none()
    if not title:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    chapters = await stored_title_chapters(
        db,
        title_id,
        language=language,
        for_chapter=for_chapter,
        source=source,
    )
    # External providers never belong on the page-rendering path, including the
    # first visit when nothing is stored yet. The client polls source state and
    # refetches this list as soon as the background import changes its counts.
    # Every enabled source this title is mapped to, not just the default
    # provider. The exclusion switch must cover this background task too: bots
    # crawl title pages just like readers, and otherwise a temporarily broken
    # source keeps consuming CPU and producing one issue per mapping even after
    # an operator excluded it from scheduled synchronization.
    background_tasks.add_task(
        refresh_title_sources,
        [title_id],
        skip_keys=settings.BACKGROUND_SYNC_EXCLUDED_KEYS,
    )
    return chapters


@router.get(
    "/{title_id}/chapters/{chapter_id}/sources",
    response_model=List[ChapterSourceResponse],
)
async def get_chapter_sources(
    title_id: int,
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    """Every translation of the title, for the reader's picker.

    Ones that published this chapter carry the chapter ID to navigate to, so
    choosing one costs no further lookup. Ones that did not come back with
    `chapter_id: None` rather than being dropped: a reader who deliberately
    picked a team reads that team's absence from the list as the team being
    gone, when the truth is only that this chapter is not theirs yet.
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

    rows = (await db.execute(
        select(SourceRelease, Team)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .outerjoin(Team, Team.id == SourceRelease.team_id)
        .where(LogicalChapter.title_id == title_id, SourceRelease.is_available.is_(True))
    )).all()

    # A site can publish the same chapter more than once — MangaDex carries one
    # release per translation group. The group tells those apart, so keep one row
    # per (source, group) and drop the rest: two options a reader cannot
    # distinguish are worse than one, and the picker showed the same site three
    # times over. Rows that actually open in our reader win over a link out.
    best: dict[tuple[str, str, Optional[str]], ChapterSourceResponse] = {}
    # Translations that exist on the title but skipped this chapter. Kept apart
    # from `best` because they are not split by scanlation group: a group only
    # earns its own row when it actually released the chapter being replaced.
    absent: dict[tuple[str, str], ChapterSourceResponse] = {}
    for release, team in rows:
        provider = registered_provider(release.source_key)
        if provider is None:
            continue
        key = translation_key(release.source_key, release.team_id)
        if release.logical_chapter_id != current.logical_chapter_id:
            absent.setdefault((release.language, key), ChapterSourceResponse(
                chapter_id=None,
                source_key=release.source_key,
                source_name=team.name if team else provider.name,
                language=release.language,
                pages_count=0,
                translation_key=key,
                team_slug=team.slug if team else None,
                team_avatar_url=absolute_media_url(team.avatar_url, storage) if team else None,
                team_is_verified=bool(team.is_verified) if team else False,
            ))
            continue
        source = ChapterSourceResponse(
            chapter_id=release.legacy_chapter_id or -release.id,
            source_key=release.source_key,
            # A team's own upload is named after the team, not after the shelf it
            # sits on: "MangaLibre" is true of every one of them and so tells a
            # reader choosing between two teams nothing at all.
            source_name=team.name if team else provider.name,
            language=release.language,
            name=release.name,
            translator=release.translator,
            pages_count=release.pages_count,
            external_url=redirect_url(release, provider.capabilities),
            translation_key=key,
            team_slug=team.slug if team else None,
            team_avatar_url=absolute_media_url(team.avatar_url, storage) if team else None,
            team_is_verified=bool(team.is_verified) if team else False,
        )
        rank = (source.external_url is None, source.pages_count)
        previous = best.get((release.language, key, release.translator))
        if previous is None or rank > (previous.external_url is None, previous.pages_count):
            best[(release.language, key, release.translator)] = source

    covered = {(language, key) for language, key, _ in best}
    options = list(best.values()) + [
        row for (language, key), row in absent.items() if (language, key) not in covered
    ]
    # Unavailable rows sink to the bottom of their language: they are context for
    # the choice, not candidates for it.
    return sorted(
        options,
        key=lambda source: (
            source.language,
            source.chapter_id is None,
            source.source_name.casefold(),
            (source.translator or "").casefold(),
        ),
    )


@router.get(
    "/{title_id}/chapters/{chapter_id}/next",
    response_model=Optional[ChapterResponse],
)
async def get_next_chapter(
    title_id: int,
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
):
    """What to read after this chapter, even once this translation has ended.

    The chapter list is filtered to one translation, so a team that has done 40
    chapters of 116 used to strand the reader at 40 while the remaining 76 sat
    on the same title under another translation. That dead end gets more likely
    the more successfully teams are promoted, so the reader hands over instead:
    the same translation wherever it goes on, and the fullest one where it does
    not. The frontend says whose chapter it is offering, so a handover is never
    silent.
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

    rows = (await db.execute(
        select(SourceRelease, LogicalChapter)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .where(
            LogicalChapter.title_id == title_id,
            SourceRelease.language == current.language,
            SourceRelease.is_available.is_(True),
        )
    )).all()

    here = translation_key(current.source_key, current.team_id)
    # One candidate per logical chapter, since the question is "what comes next
    # in the story", not "how many versions of it exist".
    chosen: dict[int, tuple[tuple, ChapterResponse]] = {}
    for release, logical in rows:
        capabilities = registered_capabilities(release.source_key)
        if capabilities is None:
            continue
        key = translation_key(release.source_key, release.team_id)
        external_url = redirect_url(release, capabilities)
        # Staying with the translation the reader chose beats every other
        # consideration; after that, a chapter that opens here beats a link out.
        rank = (key == here, external_url is None, release.pages_count)
        if logical.id in chosen and chosen[logical.id][0] >= rank:
            continue
        chosen[logical.id] = (rank, ChapterResponse(
            id=release.legacy_chapter_id or -release.id,
            mangadex_id=release.source_chapter_id,
            title_id=title_id,
            chapter_number=logical.chapter_number,
            name=release.name,
            volume_number=logical.volume_number or None,
            translator=release.translator,
            language=release.language,
            pages_count=release.pages_count,
            external_url=external_url,
            published_at=release.published_at,
            release_id=release.id,
            source_key=release.source_key,
            translation_key=key,
            legacy_chapter_id=release.legacy_chapter_id,
            logical_chapter_id=logical.id,
        ))

    ordered = sorted((chapter for _, chapter in chosen.values()), key=chapter_sort_key)
    position = next(
        (index for index, chapter in enumerate(ordered)
         if chapter.logical_chapter_id == current.logical_chapter_id),
        None,
    )
    if position is None or position + 1 >= len(ordered):
        return None
    return ordered[position + 1]


@router.get("/{title_id}/sources", response_model=List[TitleSourceResponse])
async def get_title_sources(
    title_id: int,
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    """Every translation of the title, so the chapter list can offer a choice.

    The chapter list itself shows one translation per language — whichever
    covers the title best — which leaves the others invisible unless something
    names them. Counting the logical chapters rather than the releases keeps the
    number comparable between sources that split or merge chapters differently.

    Two teams uploading the same title are two rows here, not one: they are the
    case the picker exists for, and until now they collapsed into a single
    "MangaLibre" a reader could not choose inside of.
    """
    rows = (await db.execute(
        select(SourceRelease.source_key, SourceRelease.language, SourceRelease.logical_chapter_id, Team)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .outerjoin(Team, Team.id == SourceRelease.team_id)
        .where(LogicalChapter.title_id == title_id, SourceRelease.is_available.is_(True))
    )).all()

    coverage: dict[tuple[str, str], set[int]] = {}
    named: dict[tuple[str, str], tuple[str, Optional[Team]]] = {}
    for source_key, language, logical_chapter_id, team in rows:
        key = translation_key(source_key, team.id if team is not None else None)
        coverage.setdefault((key, language), set()).add(logical_chapter_id)
        named.setdefault((key, language), (source_key, team))

    # A freshly confirmed mapping exists before its chapter refresh finishes.
    # Expose single-language mapped providers immediately so the title page can
    # say that the source is updating instead of making the successful import
    # look lost and encouraging a second click.
    mappings = (await db.scalars(select(SourceTitleMapping).where(
        SourceTitleMapping.title_id == title_id,
    ))).all()
    mapping_errors = {
        mapping.source_key: bool(mapping.chapter_refresh_error)
        for mapping in mappings
    }
    mapping_refreshed = {
        mapping.source_key: mapping.chapters_refreshed_at is not None
        for mapping in mappings
    }
    for mapping in mappings:
        source_key = mapping.source_key
        provider = registered_provider(source_key)
        if provider is None or len(provider.capabilities.supported_languages) != 1:
            continue
        language = next(iter(provider.capabilities.supported_languages))
        coverage.setdefault((source_key, language), set())
        named.setdefault((source_key, language), (source_key, None))

    sources = []
    for (key, language), logical_ids in coverage.items():
        source_key, team = named[(key, language)]
        provider = registered_provider(source_key)
        if provider is None:
            continue
        sources.append(TitleSourceResponse(
            source_key=source_key,
            source_name=team.name if team is not None else provider.name,
            language=language,
            chapters_count=len(logical_ids),
            refresh_pending=(
                not logical_ids
                and not mapping_errors.get(source_key, False)
                and not mapping_refreshed.get(source_key, False)
            ),
            refresh_error=mapping_errors.get(source_key, False),
            translation_key=key,
            team_slug=team.slug if team is not None else None,
            team_avatar_url=absolute_media_url(team.avatar_url, storage) if team is not None else None,
            team_is_verified=bool(team.is_verified) if team is not None else False,
        ))
    # During the Nyora -> MWX transition the same public site can be mapped by
    # both transports (for example nyora-weebcentral and mwx-weebcentral). It is
    # one reader-facing source. Prefer a populated MWX row; until its first sync
    # succeeds, retain the populated legacy row rather than showing an empty
    # duplicate that says "updating".
    collapsed: dict[tuple[str, str], TitleSourceResponse] = {}
    passthrough = []
    for source in sources:
        family = upstream_source_family(source.source_key)
        if family is None or source.team_slug is not None:
            passthrough.append(source)
            continue
        key = (source.language, family)
        previous = collapsed.get(key)
        rank = (source.chapters_count > 0, source.source_key.startswith("mwx-"), source.chapters_count)
        previous_rank = (
            previous.chapters_count > 0,
            previous.source_key.startswith("mwx-"),
            previous.chapters_count,
        ) if previous is not None else None
        if previous is None or rank > previous_rank:
            collapsed[key] = source
    visible_sources = [*passthrough, *collapsed.values()]
    return sorted(visible_sources, key=lambda source: (
        source.language, -source.chapters_count, source.source_name.casefold()
    ))


@router.get("/{title_id}/teams", response_model=List[TitleTeamResponse])
async def get_title_teams(
    title_id: int,
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    """The teams that put their own chapters on this title.

    A team publishes here in exchange for being found, and until now nothing on
    the page a reader actually lands on said who translated it or led anywhere
    near the team's own page. The count is of releases, not logical chapters: it
    is a measure of what this team did, not of how well the title is covered.
    """
    rows = (await db.execute(
        select(Team, func.count(SourceRelease.id))
        .join(SourceRelease, SourceRelease.team_id == Team.id)
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .where(LogicalChapter.title_id == title_id, SourceRelease.is_available.is_(True))
        .group_by(Team.id)
        .order_by(func.count(SourceRelease.id).desc(), Team.name)
    )).all()
    return [
        TitleTeamResponse(
            slug=team.slug,
            name=team.name,
            avatar_url=absolute_media_url(team.avatar_url, storage),
            is_verified=team.is_verified,
            chapters_count=chapters_count,
        )
        for team, chapters_count in rows
    ]
