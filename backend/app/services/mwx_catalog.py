"""Persistent, rate-bounded MWX catalogue discovery and metadata enrichment."""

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


def normalized_name(value: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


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
            source_id, title = entry.get("link"), (entry.get("title") or "").strip()
            if not source_id or not title:
                continue
            exists = await db.scalar(select(MwxCatalogCandidate.id).where(
                MwxCatalogCandidate.source_key == source_key,
                MwxCatalogCandidate.source_title_id == source_id,
            ))
            if exists is None:
                db.add(MwxCatalogCandidate(source_key=source_key, source_title_id=source_id,
                    catalog_title=title, cover_image=entry.get("cover")))
                report["discovered"] += 1
        cursor.next_page += pages_per_source
        await db.commit()
    return report


async def enrich_mwx_metadata(db, *, budget=300) -> dict:
    candidates = (await db.execute(
        select(MwxCatalogCandidate).where(MwxCatalogCandidate.state.in_(("pending", "retry")))
        .order_by(MwxCatalogCandidate.created_at).limit(budget)
    )).scalars().all()
    titles = (await db.execute(select(Title).options(selectinload(Title.genres)))).scalars().all()
    name_index: dict[str, set[int]] = {}
    for title in titles:
        for name in title_names(title):
            name_index.setdefault(name, set()).add(title.id)
    report = {"created": 0, "mapped_existing": 0, "ambiguous": 0, "failed": 0}
    for candidate in candidates:
        try:
            provider = chapter_provider_registry.get(candidate.source_key)
            metadata = await provider.get_metadata(candidate.source_title_id, include_chapters=False)
            snapshot = metadata_snapshot(provider, metadata)
            mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == candidate.source_key,
                SourceTitleMapping.source_title_id == metadata["link"],
            ))
            if mapping is not None:
                candidate.state, candidate.title_id, candidate.error = "imported", mapping.title_id, None
                report["mapped_existing"] += 1
                await db.commit()
                continue
            matches = set().union(*(name_index.get(normalized_name(name), set()) for name in snapshot["alt_titles"]))
            if len(matches) > 1:
                candidate.state, candidate.error = "ambiguous", "multiple exact title matches"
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
            db.add(SourceTitleMapping(title_id=title.id, source_key=candidate.source_key,
                source_title_id=metadata["link"], confirmed=True, metadata_snapshot=snapshot))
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
            retry = await db.get(MwxCatalogCandidate, candidate.id)
            retry.attempts += 1
            retry.state = "retry" if retry.attempts < 3 else "failed"
            retry.error = str(exc)[:1000]
            report["failed"] += 1
            await db.commit()
    return report


async def sync_mwx_catalog(db, *, pages_per_source=3, metadata_budget=300) -> dict:
    return {
        "discovery": await discover_mwx_catalog(db, pages_per_source=pages_per_source),
        "metadata": await enrich_mwx_metadata(db, budget=metadata_budget),
    }
