from app.services.content_moderation import has_forbidden_name, public_title_clause
import asyncio
import logging
import re
import unicodedata
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database.session import get_db
from app.models.models import Author, Title, Genre, SourceTitleMapping
from app.schemas.schemas import TitleListResponse
from app.services.mangadex_service import mangadex_service
from app.services.chapter_providers import TitleSearchProvider, chapter_provider_registry, mwx_search_provider
from app.services.mwx_catalog import import_mwx_title
from app.services.title_match import normalized_name, title_names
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


def _author_matches(word: str):
    """Match the people credited on a title as well as the title's own names."""
    return Title.authors.any(func.lower(Author.name).like(f"%{word}%"))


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


def _can_fuzzy_search(q: str) -> bool:
    """Keep noisy and very short input out of the trigram fallback."""
    return len("".join(character for character in q if character.isalnum())) >= 3


def _filtered_titles(type: Optional[str], year: Optional[int], genre: Optional[str]):
    query = select(Title).where(public_title_clause())
    if type:
        query = query.where(Title.type == type)
    if year:
        query = query.where(Title.year == year)
    if genre:
        query = query.where(Title.genres.any(Genre.name == genre))
    return query


async def _search_local(
    db: AsyncSession,
    q: str,
    type: Optional[str],
    year: Optional[int],
    genre: Optional[str],
    page: int,
    page_size: int,
):
    query = _filtered_titles(type, year, genre)

    if q:
        query = query.where(and_(*(
            or_(_name_matches(word), _author_matches(word))
            for word in _search_words(q)
        )))
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()
    result = await db.execute(
        query.options(selectinload(Title.genres), selectinload(Title.authors))
        .order_by(*_relevance(q), Title.rating.desc(), Title.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return total, result.scalars().all()


async def _search_fuzzy(
    db: AsyncSession,
    q: str,
    type: Optional[str],
    year: Optional[int],
    genre: Optional[str],
    page: int,
    page_size: int,
):
    """Use PostgreSQL's indexed word-similarity operator after an empty exact search."""
    similarity = func.word_similarity(q, Title.search_text)
    query = _filtered_titles(type, year, genre).where(literal(q).op("<%")(Title.search_text))
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    result = await db.execute(
        query.options(selectinload(Title.genres), selectinload(Title.authors))
        .order_by(similarity.desc(), Title.rating.desc(), Title.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return total, result.scalars().all()


async def _suggest_local(db: AsyncSession, q: str, limit: int):
    """Return name suggestions without doing the full result-page workload.

    Autocomplete needs only its first few rows. Counting every match and
    evaluating the correlated author predicate across the catalogue made the
    header wait several seconds before it could show six names. Author search
    remains available on the submitted results page; suggestions use the
    indexed title-name aggregate and stop at ``limit``.
    """
    query = (
        select(Title)
        .where(
            public_title_clause(),
            and_(*(_name_matches(word) for word in _search_words(q))),
        )
        .options(selectinload(Title.genres), selectinload(Title.authors))
        .order_by(*_relevance(q), Title.rating.desc(), Title.id)
        .limit(limit)
    )
    result = await db.execute(query)
    return result.scalars().all()


async def _suggest_fuzzy(db: AsyncSession, q: str, limit: int):
    similarity = func.word_similarity(q, Title.search_text)
    query = (
        select(Title)
        .where(public_title_clause(), literal(q).op("<%")(Title.search_text))
        .options(selectinload(Title.genres), selectinload(Title.authors))
        .order_by(similarity.desc(), Title.rating.desc(), Title.id)
        .limit(limit)
    )
    result = await db.execute(query)
    return result.scalars().all()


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
    """Поиск по локальной БД по названиям и авторам."""
    normalized_q = _normalize_search_text(q)
    total, titles = await _search_local(
        db, normalized_q, type, year, genre, page, page_size
    )
    if total == 0 and _can_fuzzy_search(normalized_q):
        total, titles = await _search_fuzzy(
            db, normalized_q, type, year, genre, page, page_size
        )

    return TitleListResponse(total=total, items=titles)


@router.get("/suggestions", response_model=TitleListResponse)
async def search_suggestions(
    q: str = Query(..., min_length=2, max_length=200),
    limit: int = Query(6, ge=1, le=12),
    db: AsyncSession = Depends(get_db),
):
    """Fast title-name lookup for the header autocomplete."""
    normalized_q = _normalize_search_text(q)
    titles = await _suggest_local(db, normalized_q, limit)
    if not titles and _can_fuzzy_search(normalized_q):
        titles = await _suggest_fuzzy(db, normalized_q, limit)
    return TitleListResponse(total=len(titles), items=titles)


@router.get("/sources")
async def external_search_sources():
    """Resources readers may explicitly ask to search.

    MWX owns its child list, so adding a compatible parser automatically makes
    it discoverable here without another API or frontend change.
    """
    direct = []
    for key in chapter_provider_registry.keys():
        provider = chapter_provider_registry.get(key)
        if key == "mangadex" or key.startswith("mwx-") or not isinstance(provider, TitleSearchProvider):
            continue
        languages = sorted(provider.capabilities.supported_languages)
        direct.append({
            "key": key, "provider": key, "name": provider.name,
            "language": languages[0] if len(languages) == 1 else "multi", "importable": True,
        })
    return {"items": [
        {"key": "mangadex", "provider": "mangadex", "name": "MangaDex", "language": "multi", "importable": True},
        *[
            {**item, "key": f"mwx:{item['key']}", "provider": "mwx", "importable": True}
            for item in mwx_search_provider.sources()
        ],
        *direct,
    ]}


def _mangadex_title(item: dict) -> str:
    attributes = item.get("attributes") or {}
    names = attributes.get("title") or {}
    return names.get("ru") or names.get("en") or next(iter(names.values()), "")


@router.get("/external")
async def search_external(
    source: str = Query(..., min_length=1, max_length=100),
    q: str = Query(..., min_length=1, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    """Run one user-selected external search with a bounded wait."""
    query = _normalize_search_text(q)
    try:
        if source == "mangadex":
            payload = await asyncio.wait_for(mangadex_service.search_manga(query), timeout=12)
            items = [
                {"source_id": item.get("id"), "title": _mangadex_title(item), "cover_url": None}
                for item in payload.get("data", [])
                if (
                    item.get("id")
                    and _mangadex_title(item)
                    and (item.get("attributes") or {}).get("contentRating", "safe") == "safe"
                    and not has_forbidden_name(
                        (item.get("attributes") or {}).get("title"),
                        (item.get("attributes") or {}).get("altTitles"),
                    )
                )
            ]
        elif source.startswith("mwx:"):
            parser = source.partition(":")[2]
            candidates = await asyncio.wait_for(
                mwx_search_provider.search_titles(query, source=parser, page=page), timeout=12
            )
            items = [
                {"source_id": item.source_id, "title": item.title, "cover_url": item.cover_url}
                for item in candidates if not has_forbidden_name(item.title)
            ]
        else:
            provider = chapter_provider_registry.get(source)
            if not isinstance(provider, TitleSearchProvider):
                raise LookupError("Источник не поддерживает поиск тайтлов")
            candidates = await asyncio.wait_for(provider.search_titles(query, page=page), timeout=12)
            items = [
                {"source_id": item.source_id, "title": item.title, "cover_url": item.cover_url}
                for item in candidates if not has_forbidden_name(item.title)
            ]
    except asyncio.TimeoutError as exc:
        raise HTTPException(504, "Источник не ответил вовремя") from exc
    except HTTPException:
        raise
    except (LookupError, ValueError) as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, "Источник поиска временно недоступен") from exc
    return {"source": source, "items": items[:30]}


class ExternalImportRequest(BaseModel):
    source: str = Field(min_length=1, max_length=100)
    source_id: str = Field(min_length=1, max_length=2000)
    title: str | None = Field(default=None, max_length=500)
    cover_url: str | None = Field(default=None, max_length=2000)


@router.post("/external/import")
async def import_external_title(payload: ExternalImportRequest, db: AsyncSession = Depends(get_db)):
    """Import the result the reader explicitly selected and return its local ID."""
    try:
        if payload.source == "mangadex":
            # Nothing above this line has touched `db`: the handler takes no
            # authenticating dependency, so the session has emitted no
            # statement and holds no pooled connection while MangaDex is
            # waited on. `sync_manga` below is the first. A query added above
            # here silently puts a connection back across the fetch -- see
            # 64ef240 and services/mwx_catalog.py:import_mwx_title.
            detail = await asyncio.wait_for(mangadex_service.get_manga_detail(payload.source_id), timeout=12)
            if (detail.get("data", {}).get("attributes") or {}).get("contentRating", "safe") != "safe":
                raise HTTPException(404, "Тайтл недоступен")
            title = await SyncService(db).sync_manga(detail["data"])
            await db.commit()
        elif payload.source.startswith("mwx:"):
            parser = payload.source.partition(":")[2]
            mwx_search_provider.get_source(parser)  # reject hidden/disabled parsers
            title = await asyncio.wait_for(import_mwx_title(
                db, source_key=f"mwx-{parser}", source_title_id=payload.source_id,
                searched_title=payload.title,
            ), timeout=45)
        else:
            provider = chapter_provider_registry.get(payload.source)
            if not isinstance(provider, TitleSearchProvider) or not payload.title:
                raise HTTPException(404, "Источник импорта не найден")
            mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == payload.source,
                SourceTitleMapping.source_title_id == payload.source_id,
            ))
            title = await db.get(Title, mapping.title_id) if mapping else None
            if title is None:
                candidates = (await db.scalars(
                    select(Title).where(Title.search_text.like(f"%{_normalize_search_text(payload.title)}%"))
                    .limit(30)
                )).all()
                matches = [item for item in candidates if normalized_name(payload.title) in title_names(item)]
                if len(matches) > 1:
                    raise ValueError("Найдено несколько тайтлов с таким названием; требуется ручное объединение")
                title = matches[0] if matches else Title(
                    mangadex_id="local:" + str(uuid.uuid4()), title=payload.title,
                    localized_titles={}, alt_titles=[payload.title], cover_image=payload.cover_url,
                    available_chapter_languages=sorted(provider.capabilities.supported_languages),
                )
                if not matches:
                    db.add(title)
                    await db.flush()
                mapping = await db.scalar(select(SourceTitleMapping).where(
                    SourceTitleMapping.title_id == title.id,
                    SourceTitleMapping.source_key == payload.source,
                ))
                if mapping is None:
                    db.add(SourceTitleMapping(
                        title_id=title.id, source_key=payload.source,
                        source_title_id=payload.source_id, confirmed=True,
                    ))
                else:
                    mapping.source_title_id, mapping.confirmed = payload.source_id, True
                await db.commit()
    except asyncio.TimeoutError as exc:
        await db.rollback()
        raise HTTPException(504, "Источник не ответил вовремя") from exc
    except HTTPException:
        raise
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        await db.rollback()
        logger.warning("Explicit external title import failed", exc_info=True)
        raise HTTPException(502, "Не удалось добавить тайтл из источника") from exc
    return {"title_id": title.id}


@router.get("/mangadex")
async def search_mangadex(
    q: str = Query("", min_length=1),
    limit: int = Query(25, ge=1, le=100),
):
    """Поиск в MangaDex (внешний источник)"""
    try:
        data = await mangadex_service.search_manga(q)
        data["data"] = [item for item in data.get("data", []) if (
            (item.get("attributes") or {}).get("contentRating", "safe") == "safe"
            and not has_forbidden_name(
                (item.get("attributes") or {}).get("title"),
                (item.get("attributes") or {}).get("altTitles"),
            )
        )]
        return data
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ошибка MangaDex: {str(e)}")
