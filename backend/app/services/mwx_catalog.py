"""Discover MWX catalogue entries and attach or create titles safely."""

import re
import unicodedata
import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.models import Genre, SourceTitleMapping, Title, TitleGenre
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.mwx import MwxChapterProvider
from app.services.genres import get_or_create_genre
from app.services.mwx_metadata import metadata_snapshot


def normalized_name(value: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def title_names(title: Title) -> set[str]:
    values = [title.title, *(title.localized_titles or {}).values()]
    for item in title.alt_titles or []:
        values.extend(item.values() if isinstance(item, dict) else [item])
    return {normalized_name(value) for value in values if isinstance(value, str) and normalized_name(value)}


async def sync_mwx_catalog(db, *, max_pages=1, new_per_source=3, languages: frozenset[str] | None = None) -> dict:
    titles = (await db.execute(select(Title).options(selectinload(Title.genres)))).scalars().all()
    name_index: dict[str, set[int]] = {}
    for title in titles:
        for name in title_names(title):
            name_index.setdefault(name, set()).add(title.id)
    mapped = set((await db.execute(select(
        SourceTitleMapping.source_key, SourceTitleMapping.source_title_id
    ))).all())
    report = {"created": 0, "mapped_existing": 0, "skipped_ambiguous": 0, "failed": []}

    for source_key in chapter_provider_registry.keys():
        provider = chapter_provider_registry.get(source_key)
        if not isinstance(provider, MwxChapterProvider):
            continue
        if languages and provider.language not in languages:
            continue
        created_for_source = 0
        try:
            candidates = await provider.get_catalog(max_pages=max_pages)
        except Exception as exc:
            report["failed"].append({"source": source_key, "error": str(exc)})
            continue
        for candidate in candidates:
            url = candidate.get("link")
            if not url or (source_key, url) in mapped:
                continue
            # Once the creation budget is spent, catalogue titles can still be
            # attached to known works. Avoid fetching full metadata for rows
            # whose catalogue name cannot possibly be an exact match.
            catalogue_names = {
                normalized_name(name)
                for name in re.split(r"\s*[|]\s*|\s+/\s+", candidate.get("title", ""))
                if normalized_name(name)
            }
            catalogue_matches = set().union(
                *(name_index.get(name, set()) for name in catalogue_names)
            ) if catalogue_names else set()
            if created_for_source >= new_per_source and not catalogue_matches:
                continue
            try:
                metadata = await provider.get_metadata(url)
                chapters = provider.chapters_from_metadata(metadata)
                snapshot = metadata_snapshot(provider, metadata)
                wanted = {normalized_name(name) for name in snapshot["alt_titles"] if normalized_name(name)}
                matches = set().union(*(name_index.get(name, set()) for name in wanted)) if wanted else set()
                matches |= catalogue_matches
                if len(matches) > 1:
                    report["skipped_ambiguous"] += 1
                    continue
                is_new = not matches
                if matches:
                    title = await db.scalar(
                        select(Title)
                        .where(Title.id == next(iter(matches)))
                        .options(selectinload(Title.genres))
                    )
                else:
                    title = Title(
                        mangadex_id="local:" + str(uuid.uuid4()),
                        title=snapshot["title"],
                        localized_titles={provider.language: snapshot["localized_title"]},
                        alt_titles=snapshot["alt_titles"],
                        description=snapshot["description"], cover_image=snapshot["cover_image"],
                        status=snapshot["status"], is_adult=snapshot["is_adult"],
                        available_chapter_languages=[provider.language],
                        chapter_counts_by_language={provider.language: len(chapters)},
                    )
                    db.add(title)
                    await db.flush()
                db.add(SourceTitleMapping(
                    title_id=title.id, source_key=source_key,
                    source_title_id=metadata["link"], confirmed=True,
                    metadata_snapshot=snapshot,
                ))
                existing_genres = set((await db.execute(
                    select(TitleGenre.genre_id).where(TitleGenre.title_id == title.id)
                )).scalars())
                for name in snapshot["genres"]:
                    genre = await db.scalar(select(Genre).where(Genre.name == name))
                    genre_id = genre.id if genre else await get_or_create_genre(db, name)
                    if genre_id not in existing_genres:
                        db.add(TitleGenre(title_id=title.id, genre_id=genre_id))
                        existing_genres.add(genre_id)
                await db.commit()
                mapped.add((source_key, metadata["link"]))
                if is_new:
                    for name in wanted:
                        name_index.setdefault(name, set()).add(title.id)
                    report["created"] += 1
                    created_for_source += 1
                else:
                    report["mapped_existing"] += 1
            except Exception as exc:
                await db.rollback()
                report["failed"].append({"source": source_key, "url": url, "error": str(exc)})
    return report
