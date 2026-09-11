"""Persistent, rate-bounded MWX catalogue discovery and metadata enrichment."""

import asyncio
import re
import unicodedata
import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.models import MwxCatalogCandidate, MwxCatalogCursor, SourceTitleMapping, Title, TitleGenre
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.mangabuff import MwxMangabuffProvider
from app.services.chapter_providers.mwx import MwxChapterProvider
from app.services.genres import get_or_create_genre
from app.services.mwx_metadata import cover_proxy_url, metadata_snapshot


# Each individual MWX provider already admits at most two simultaneous
# requests. This cap prevents a wide catalogue batch from opening connections
# to every source at once while still keeping slow sources from serializing
# the entire import.
METADATA_FETCH_CONCURRENCY = 12


def normalized_name(value: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def database_text(value: object | None) -> str | None:
    """Drop malformed Unicode code units returned by a third-party parser.

    A few catalogue pages contain isolated UTF-16 surrogates.  PostgreSQL only
    accepts valid UTF-8, and one such title must not abort the entire MWX pass.
    """
    if value is None:
        return None
    return str(value).encode("utf-8", "replace").decode("utf-8")


def title_names(title: Title) -> set[str]:
    values = [title.title, *(title.localized_titles or {}).values()]
    for alternative in title.alt_titles or []:
        values.extend(alternative.values() if isinstance(alternative, dict) else [alternative])
    return {normalized_name(value) for value in values if isinstance(value, str) and normalized_name(value)}


def is_mwx(provider) -> bool:
    return isinstance(provider, (MwxChapterProvider, MwxMangabuffProvider))


async def discover_mwx_catalog(db, *, pages_per_source=3) -> dict:
    report = {"discovered": 0, "sources_failed": []}
    for source_key in chapter_provider_registry.keys():
        provider = chapter_provider_registry.get(source_key)
        if not is_mwx(provider):
            continue
        cursor = await db.get(MwxCatalogCursor, source_key)
        if cursor is None:
            cursor = MwxCatalogCursor(source_key=source_key, next_page=1)
            db.add(cursor)
            await db.flush()
        try:
            entries = await provider.get_catalog(max_pages=pages_per_source, start_page=cursor.next_page)
        except Exception as exc:
            report["sources_failed"].append({"source": source_key, "error": str(exc)})
            continue
        for entry in entries:
            source_id = database_text(entry.get("link"))
            title = (database_text(entry.get("title")) or "").strip()
            cover_image = database_text(entry.get("cover"))
            if not source_id or not title:
                continue
            exists = await db.scalar(select(MwxCatalogCandidate.id).where(
                MwxCatalogCandidate.source_key == source_key,
                MwxCatalogCandidate.source_title_id == source_id,
            ))
            if exists is None:
                db.add(MwxCatalogCandidate(source_key=source_key, source_title_id=source_id,
                    catalog_title=title, cover_image=cover_image))
                report["discovered"] += 1
        cursor.next_page += pages_per_source
        await db.commit()
    return report


async def enrich_mwx_metadata(db, *, budget_per_source=200) -> dict:
    """Enrich a fair, bounded metadata batch from every MWX source."""
    source_keys = (await db.execute(
        select(MwxCatalogCandidate.source_key)
        .where(MwxCatalogCandidate.state.in_(("pending", "retry")))
        .distinct()
        .order_by(MwxCatalogCandidate.source_key)
    )).scalars().all()
    candidates = []
    for source_key in source_keys:
        rows = (await db.execute(
            select(MwxCatalogCandidate)
            .where(
                MwxCatalogCandidate.source_key == source_key,
                MwxCatalogCandidate.state.in_(("pending", "retry")),
            )
            .order_by(MwxCatalogCandidate.created_at)
            .limit(budget_per_source)
        )).scalars().all()
        candidates.extend(rows)
    titles = (await db.execute(select(Title).options(selectinload(Title.genres)))).scalars().all()
    name_index: dict[str, set[int]] = {}
    for title in titles:
        for name in title_names(title):
            name_index.setdefault(name, set()).add(title.id)
    report = {"created": 0, "mapped_existing": 0, "ambiguous": 0, "failed": 0}

    # Database work must remain ordered: two source cards can resolve to the
    # same local title. Remote reads do not have that dependency, so fetch all
    # metadata concurrently before applying the results one by one.
    fetch_limit = asyncio.Semaphore(METADATA_FETCH_CONCURRENCY)

    async def fetch(candidate):
        async with fetch_limit:
            try:
                provider = chapter_provider_registry.get(candidate.source_key)
                metadata = await provider.get_metadata(candidate.source_title_id, include_chapters=False)
                return candidate.id, metadata_snapshot(provider, metadata), metadata["link"], None
            except Exception as exc:  # recorded against this candidate below
                return candidate.id, None, None, exc

    fetched = await asyncio.gather(*(fetch(candidate) for candidate in candidates))
    for candidate_id, snapshot, source_title_id, fetch_error in fetched:
        try:
            candidate = await db.get(MwxCatalogCandidate, candidate_id)
            if candidate is None or candidate.state not in {"pending", "retry"}:
                continue
            if fetch_error is not None:
                raise fetch_error
            mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == candidate.source_key,
                SourceTitleMapping.source_title_id == source_title_id,
            ))
            if mapping is not None:
                candidate.state, candidate.title_id, candidate.error = "imported", mapping.title_id, None
                report["mapped_existing"] += 1
                await db.commit()
                continue
            matches = set().union(*(name_index.get(normalized_name(name), set()) for name in snapshot["alt_titles"]))
            if len(matches) > 1:
                candidate.state = "ambiguous"
                candidate.error = "multiple exact title matches:" + ",".join(map(str, sorted(matches)))
                report["ambiguous"] += 1
                await db.commit()
                continue
            title = await db.get(Title, next(iter(matches))) if matches else None
            if title is None:
                title = Title(mangadex_id="local:" + str(uuid.uuid4()), title=snapshot["title"],
                    localized_titles={snapshot["language"]: snapshot["localized_title"]},
                    alt_titles=snapshot["alt_titles"], description=snapshot["description"],
                    cover_image=snapshot["cover_image"], status=snapshot["status"],
                    is_adult=snapshot["is_adult"], available_chapter_languages=[snapshot["language"]])
                db.add(title)
                await db.flush()
                if snapshot["cover_image"]:
                    title.cover_image = cover_proxy_url(title.id)
                for name in title_names(title):
                    name_index.setdefault(name, set()).add(title.id)
                report["created"] += 1
            else:
                report["mapped_existing"] += 1
            # A source can expose the same work through more than one catalogue
            # URL. The title already owns this provider, so retain its canonical
            # mapping and mark this duplicate candidate resolved instead of
            # violating uq_title_source and retrying it forever.
            title_mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.title_id == title.id,
                SourceTitleMapping.source_key == candidate.source_key,
            ))
            if title_mapping is None:
                db.add(SourceTitleMapping(title_id=title.id, source_key=candidate.source_key,
                    source_title_id=source_title_id, confirmed=True, metadata_snapshot=snapshot))
            candidate.state, candidate.title_id, candidate.error = "imported", title.id, None
            for name in snapshot["genres"]:
                genre_id = await get_or_create_genre(db, name)
                exists = await db.scalar(select(TitleGenre).where(
                    TitleGenre.title_id == title.id, TitleGenre.genre_id == genre_id))
                if exists is None:
                    db.add(TitleGenre(title_id=title.id, genre_id=genre_id))
            await db.commit()
        except Exception as exc:
            await db.rollback()
            retry = await db.get(MwxCatalogCandidate, candidate_id)
            retry.attempts += 1
            retry.state = "retry" if retry.attempts < 3 else "failed"
            retry.error = str(exc)[:1000]
            report["failed"] += 1
            await db.commit()
    return report


async def sync_mwx_catalog(db, *, pages_per_source=3, metadata_budget_per_source=200) -> dict:
    return {
        "discovery": await discover_mwx_catalog(db, pages_per_source=pages_per_source),
        "metadata": await enrich_mwx_metadata(db, budget_per_source=metadata_budget_per_source),
    }


def _remember_searched_title(title: Title, value: str | None, language: str) -> None:
    """Keep the human-visible name that led to an explicit import."""
    names = [part.strip() for part in re.split(r"\s*[|]\s*|\s+[/]\s+", value or "") if part.strip()]
    if not names:
        return
    title.alt_titles = list(dict.fromkeys([*(title.alt_titles or []), *names]))
    localized = dict(title.localized_titles or {})
    # MWX's result-list name can be more useful than its detail endpoint name
    # (MangaLib is one such source). Do not overwrite an existing translation.
    localized.setdefault(language, names[0])
    title.localized_titles = localized


async def import_mwx_title(
    db, *, source_key: str, source_title_id: str, searched_title: str | None = None,
    force_create: bool = False,
) -> Title:
    """Import one explicitly selected search result, with normal deduplication."""
    provider = chapter_provider_registry.get(source_key)
    if not is_mwx(provider):
        raise LookupError("Источник не является MWX-провайдером")
    existing = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.source_key == source_key,
        SourceTitleMapping.source_title_id == source_title_id,
    ))
    if existing is not None:
        title = await db.get(Title, existing.title_id)
        _remember_searched_title(title, searched_title, provider.language)
        await db.commit()
        return title

    metadata = await provider.get_metadata(source_title_id, include_chapters=False)
    snapshot = metadata_snapshot(provider, metadata)
    titles = (await db.execute(select(Title).options(selectinload(Title.genres)))).scalars().all()
    matches = [title for title in titles if title_names(title).intersection(
        normalized_name(name) for name in snapshot["alt_titles"]
    )]
    if not force_create and len({title.id for title in matches}) > 1:
        raise ValueError("Найдено несколько тайтлов с таким названием; требуется ручное объединение")
    title = None if force_create else (matches[0] if matches else None)
    if title is None:
        title = Title(
            mangadex_id="local:" + str(uuid.uuid4()), title=snapshot["title"],
            localized_titles={snapshot["language"]: snapshot["localized_title"]},
            alt_titles=snapshot["alt_titles"], description=snapshot["description"],
            cover_image=snapshot["cover_image"], status=snapshot["status"],
            is_adult=snapshot["is_adult"], available_chapter_languages=[snapshot["language"]],
        )
        db.add(title)
        await db.flush()
        if snapshot["cover_image"]:
            title.cover_image = cover_proxy_url(title.id)
    _remember_searched_title(title, searched_title, provider.language)
    mapping = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.title_id == title.id,
        SourceTitleMapping.source_key == source_key,
    ))
    if mapping is None:
        mapping = SourceTitleMapping(title_id=title.id, source_key=source_key)
        db.add(mapping)
    mapping.source_title_id = metadata["link"]
    mapping.confirmed = True
    mapping.metadata_snapshot = snapshot
    for name in snapshot["genres"]:
        genre_id = await get_or_create_genre(db, name)
        exists = await db.scalar(select(TitleGenre).where(
            TitleGenre.title_id == title.id, TitleGenre.genre_id == genre_id,
        ))
        if exists is None:
            db.add(TitleGenre(title_id=title.id, genre_id=genre_id))
    await db.commit()
    return title
