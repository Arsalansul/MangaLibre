"""Preview or import a title through an enabled MWX provider.

python -m app.scripts.import_mwx_title --source mwx-SOURCE --url URL [--type manga] [--apply]
Existing title matches are reported; mapping requires explicit --title-id.
"""
import argparse
import asyncio
import json
import re
import unicodedata
import uuid

from sqlalchemy import select

from app.database.session import async_session
from app.models.models import Title, SourceTitleMapping, TitleGenre
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.mwx import plain
from app.services.genres import normalize_genre_name, resolve_genre_id
from app.services.mwx_metadata import is_mwx_provider, metadata_snapshot
from app.services.sync_service import SyncService


def normalize(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def matching_titles(rows, names):
    """Names already in the catalogue that plausibly denote this same work.

    Lived in import_mangabuff_title until MangaBuff stopped being a source with
    its own importer; this was always the shared half of that script.
    """
    wanted = {normalize(name) for name in names if len(normalize(name)) >= 5}
    matches = []
    for row in rows:
        alternatives = row.alt_titles or []
        names_in_db = [row.title, *(row.localized_titles or {}).values()]
        for alt in alternatives:
            names_in_db.extend(alt.values() if isinstance(alt, dict) else [alt])
        found = {normalize(name) for name in names_in_db if isinstance(name, str)}
        if any(a == b or (min(len(a), len(b)) >= 10
                         and min(len(a), len(b)) / max(len(a), len(b)) >= 0.8
                         and (a in b or b in a))
               for a in wanted for b in found):
            matches.append({"id": row.id, "title": row.title})
    return matches


def metadata_names(metadata, aliases=()):
    title = plain(metadata.get("title", "")).strip(" |")
    title = re.sub(r"\s*\[Doujinshi\]$", "", title, flags=re.I)
    names = [title, *re.split(r"\s*[|]\s*|\s+/\s+", title)]
    names += re.findall(r"\(([^)]+)\)", title)
    if "(" in title:
        names.append(title.split("(", 1)[0].strip())
    return list(dict.fromkeys(plain(name) for name in [*names, *metadata.get("alt_titles", []), *aliases] if plain(name)))


async def run(args):
    provider = chapter_provider_registry.get(args.source)
    if not is_mwx_provider(provider):
        raise SystemExit("Expected an enabled MWX source")
    metadata = await provider.get_metadata(args.url)
    names = metadata_names(metadata, args.alias or [])
    chapters = provider.chapters_from_metadata(metadata)
    if not names or not chapters:
        raise SystemExit("Empty metadata or chapter list")
    async with async_session() as db:
        rows = (await db.execute(select(Title))).scalars().all()
        matches = matching_titles(rows, names)
        mapping = await db.scalar(select(SourceTitleMapping).where(
            SourceTitleMapping.source_key == provider.key, SourceTitleMapping.source_title_id == metadata["link"]))
        report = {"source": provider.key, "url": metadata["link"], "names": names,
                  "chapters": len(chapters), "matches": matches,
                  "existing_mapping": mapping.title_id if mapping else None}
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
        if not args.apply:
            return report
        if mapping:
            raise SystemExit("Source already mapped; use the normal chapter sync")
        if args.title_id:
            title = await db.get(Title, args.title_id)
            if not title:
                raise SystemExit("Target title does not exist")
            if await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == provider.key, SourceTitleMapping.title_id == title.id)):
                raise SystemExit("Target title already has this source")
        else:
            reviewed_distinct = set(getattr(args, "distinct_from_title_id", None) or [])
            if any(match["id"] not in reviewed_distinct for match in matches):
                raise SystemExit("Potential duplicate: review and supply --title-id to map it")
            if not args.type:
                raise SystemExit("A new title requires its verified --type")
            primary = re.split(r"\s*[|]\s*|\s+/\s+", names[0])[0].strip()
            title = Title(mangadex_id="local:" + str(uuid.uuid4()), title=primary,
                localized_titles={provider.language: primary},
                alt_titles=names, description=plain(metadata.get("summary", "")) or None,
                cover_image=metadata.get("cover") or None, type=args.type,
                status={"complete": "completed", "single": "completed"}.get(metadata.get("status"), metadata.get("status") or None),
                content_rating=(
                    "explicit" if getattr(provider, "parser", "") == "hentai2read"
                    else "mature" if metadata.get("is_mature", False) or getattr(provider, "spec", {}).get("adult", False)
                    else "safe"
                ),
                is_adult=False,
                available_chapter_languages=[provider.language],
                chapter_counts_by_language={provider.language: len(chapters)})
            db.add(title)
            await db.flush()
            genre_ids = set()
            for name in dict.fromkeys(
                normalized for raw in metadata.get("genres", [])
                if (normalized := normalize_genre_name(plain(raw)))
            ):
                genre_id = await resolve_genre_id(db, name)
                # Different source labels can mean the same genre. The join
                # table is keyed by (title_id, genre_id), so add it once.
                if genre_id is not None and genre_id not in genre_ids:
                    db.add(TitleGenre(title_id=title.id, genre_id=genre_id))
                    genre_ids.add(genre_id)
        title_id = title.id
        db.add(SourceTitleMapping(
            title_id=title_id, source_key=provider.key,
            source_title_id=metadata["link"], confirmed=True,
            metadata_snapshot=metadata_snapshot(provider, metadata),
        ))
        await db.flush()
        # Use the same fresh snapshot already previewed, within this transaction.
        sync = SyncService(db, chapter_provider=provider)
        await sync._sync_provider_records(metadata["link"], title_id, list(chapters), (provider.language,))
        title.available_chapter_languages = sorted(set(title.available_chapter_languages or []) | {provider.language})
        await db.commit()
        result = {"title_id": title_id, "source": provider.key, "releases": len(chapters), "new": not bool(args.title_id)}
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--title-id", type=int)
    parser.add_argument("--type", choices=["manga", "manhwa", "manhua", "onemanga"])
    parser.add_argument("--alias", action="append")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--distinct-from-title-id", type=int, action="append",
                        help="Explicitly reviewed namesake that is a different work; repeat for each collision")
    asyncio.run(run(parser.parse_args()))
