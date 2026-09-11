"""Import one NEW Mangabuff title. Preview is the default; --apply writes it.

python -m app.scripts.import_mangabuff_title https://mangabuff.ru/manga/SLUG --type manhwa [--apply]
"""
import argparse
import asyncio
import json
import re
import unicodedata

from sqlalchemy import select

from app.database.session import async_session
from app.models.models import Genre, SourceTitleMapping, Title, TitleGenre
from app.services.chapter_providers.mangabuff import MwxMangabuffProvider
from app.services.genres import get_or_create_genre, normalize_genre_name
from app.services.mwx_metadata import metadata_snapshot
from app.services.sync_service import SyncService


def normalize(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def matching_titles(rows, names):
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


async def run(args):
    provider = MwxMangabuffProvider()
    metadata = await provider.get_metadata(args.url)
    names = [name.strip() for name in metadata["title"].split(" / ") if name.strip()]
    names.extend(args.alias or [])
    names = list(dict.fromkeys(names + metadata.get("alt_titles", [])))
    chapters = provider.chapters_from_metadata(metadata)
    identity = "local:mangabuff:" + metadata["uniq"]
    async with async_session() as db:
        rows = (await db.execute(select(Title))).scalars().all()
        matches = matching_titles(rows, names)
        existing = await db.scalar(select(SourceTitleMapping).where(
            SourceTitleMapping.source_key == provider.key,
            SourceTitleMapping.source_title_id == metadata["link"],
        ))
        report = {"source": metadata["link"], "names": names, "chapters": len(chapters),
                  "checked_titles": len(rows), "possible_duplicates": matches,
                  "existing_mapping": existing.title_id if existing else None,
                  "metadata": {k: v for k, v in metadata.items() if k != "chapters"}}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not args.apply:
            return
        if matches or existing or any(row.mangadex_id == identity for row in rows):
            raise SystemExit("Import refused: possible existing title; review the preview")
        if not names or not chapters:
            raise SystemExit("Import refused: empty title or chapter list")
        title = Title(
            mangadex_id=identity, title=names[0], localized_titles={"ru": names[0]},
            alt_titles=names[1:], description=metadata.get("summary"),
            cover_image=metadata.get("cover"),
            status={"complete": "completed"}.get(metadata.get("status"), metadata.get("status") or None),
            type=args.type, is_adult=metadata.get("is_mature", False),
            available_chapter_languages=["ru"],
            chapter_counts_by_language={"ru": len({ch.chapter_number for ch in chapters})},
        )
        db.add(title)
        await db.flush()
        title_id = title.id
        for name in dict.fromkeys(
            normalized for raw in metadata.get("genres", [])
            if (normalized := normalize_genre_name(raw))
        ):
            genre = await db.scalar(select(Genre).where(Genre.name == name))
            genre_id = genre.id if genre else await get_or_create_genre(db, name)
            db.add(TitleGenre(title_id=title_id, genre_id=genre_id))
        db.add(SourceTitleMapping(
            title_id=title_id, source_key=provider.key,
            source_title_id=metadata["link"], confirmed=True,
            metadata_snapshot=metadata_snapshot(provider, metadata),
        ))
        await db.flush()
        count = await SyncService(db, chapter_provider=provider).sync_provider_releases(metadata["link"], title_id)
        print(json.dumps({"imported_title_id": title_id, "releases": count}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--type", choices=["manga", "manhwa", "manhua", "onemanga"], required=True)
    parser.add_argument("--alias", action="append", help="Additional known names for duplicate detection")
    parser.add_argument("--apply", action="store_true")
    asyncio.run(run(parser.parse_args()))
