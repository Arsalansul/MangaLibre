"""Export or import a completed ReManga catalogue pass without source reads.

The bundle carries source snapshots and stable source identities.  Import maps
existing production titles through their other source mappings and allocates
fresh production IDs for genuinely new titles, so local and production
sequences are allowed to have diverged.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select

from app.database.session import async_session
from app.models.models import (
    MwxCatalogCandidate, MwxCatalogCursor, SourceTitleMapping, Title, TitleGenre,
)
from app.services.authors import link_authors
from app.services.genres import resolve_genre_id
from app.services.mwx_catalog import (
    create_title_from_snapshot, enforce_source_age_rating, title_by_external_id,
)
from app.services.title_index import matching_titles, remember_names


SOURCE_KEY = "mwx-remanga"
BUNDLE_VERSION = 1


def write_row(stream, row: dict) -> None:
    stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
    stream.write("\n")


async def export_bundle(path: Path) -> dict[str, int]:
    path.parent.mkdir(parents=True, exist_ok=True)
    counts = {"mappings": 0, "candidates": 0}
    db = async_session()
    stream = gzip.open(path, "wt", encoding="utf-8")
    try:
        cursor = await db.get(MwxCatalogCursor, SOURCE_KEY)
        write_row(stream, {
            "type": "header", "version": BUNDLE_VERSION,
            "source_key": SOURCE_KEY,
            "next_page": cursor.next_page if cursor else 1,
            "exhausted": bool(cursor and cursor.exhausted),
        })

        remanga_title_ids = select(SourceTitleMapping.title_id).where(
            SourceTitleMapping.source_key == SOURCE_KEY
        )
        anchors: dict[int, list[list[str]]] = defaultdict(list)
        rows = (await db.execute(
            select(
                SourceTitleMapping.title_id, SourceTitleMapping.source_key,
                SourceTitleMapping.source_title_id,
            ).where(
                SourceTitleMapping.title_id.in_(remanga_title_ids),
                SourceTitleMapping.source_key != SOURCE_KEY,
            ).order_by(SourceTitleMapping.title_id, SourceTitleMapping.id)
        )).all()
        for title_id, source_key, source_title_id in rows:
            anchors[title_id].append([source_key, source_title_id])

        mappings = (await db.execute(
            select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == SOURCE_KEY
            ).order_by(SourceTitleMapping.id)
        )).scalars().all()
        for mapping in mappings:
            write_row(stream, {
                "type": "mapping",
                "local_title_id": mapping.title_id,
                "source_title_id": mapping.source_title_id,
                "confirmed": mapping.confirmed,
                "snapshot": mapping.metadata_snapshot,
                "anchors": anchors.get(mapping.title_id, []),
            })
            counts["mappings"] += 1

        candidates = (await db.execute(
            select(MwxCatalogCandidate).where(
                MwxCatalogCandidate.source_key == SOURCE_KEY
            ).order_by(MwxCatalogCandidate.id)
        )).scalars().all()
        for candidate in candidates:
            write_row(stream, {
                "type": "candidate",
                "local_title_id": candidate.title_id,
                "source_title_id": candidate.source_title_id,
                "catalog_title": candidate.catalog_title,
                "cover_image": candidate.cover_image,
                "state": candidate.state,
                "attempts": candidate.attempts,
                "error": candidate.error,
                "snapshot": candidate.metadata_snapshot,
                "group_key": candidate.group_key,
            })
            counts["candidates"] += 1
    finally:
        stream.close()
        await db.close()
    return counts


async def _existing_identity_map(db) -> dict[tuple[str, str], int]:
    rows = (await db.execute(select(
        SourceTitleMapping.source_key, SourceTitleMapping.source_title_id,
        SourceTitleMapping.title_id,
    ))).all()
    return {(source_key, source_title_id): title_id
            for source_key, source_title_id, title_id in rows}


async def _link_snapshot(db, title_id: int, snapshot: dict) -> None:
    await link_authors(
        db, title_id, snapshot.get("authors") or [], snapshot.get("credits"),
    )
    for name in snapshot.get("genres") or []:
        genre_id = await resolve_genre_id(db, name)
        if genre_id is None:
            continue
        exists = await db.scalar(select(TitleGenre).where(
            TitleGenre.title_id == title_id, TitleGenre.genre_id == genre_id,
        ))
        if exists is None:
            db.add(TitleGenre(title_id=title_id, genre_id=genre_id))


async def import_bundle(path: Path, *, batch_size: int = 200) -> dict[str, int]:
    report = {
        "created": 0, "mapped": 0, "existing": 0, "conflicts": 0,
        "candidates": 0,
    }
    local_to_prod: dict[int, int] = {}
    header = None
    candidate_rows: list[dict] = []
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        rows = (json.loads(line) for line in stream if line.strip())
        async with async_session() as db:
            identities = await _existing_identity_map(db)
            pending = 0
            for row in rows:
                kind = row.get("type")
                if kind == "header":
                    if row.get("version") != BUNDLE_VERSION or row.get("source_key") != SOURCE_KEY:
                        raise ValueError("Unsupported ReManga migration bundle")
                    header = row
                    continue
                if kind == "candidate":
                    candidate_rows.append(row)
                    continue
                if kind != "mapping":
                    raise ValueError(f"Unknown bundle record: {kind!r}")

                identity = (SOURCE_KEY, row["source_title_id"])
                title_id = identities.get(identity)
                if title_id is not None:
                    local_to_prod[row["local_title_id"]] = title_id
                    report["existing"] += 1
                    continue

                anchored = {
                    identities[(source_key, source_title_id)]
                    for source_key, source_title_id in row.get("anchors") or []
                    if (source_key, source_title_id) in identities
                }
                snapshot = row.get("snapshot") or {}
                if len(anchored) > 1:
                    report["conflicts"] += 1
                    continue
                title_id = next(iter(anchored), None)
                if title_id is None:
                    known = await title_by_external_id(db, snapshot)
                    matches = {known.id} if known is not None else await matching_titles(db, snapshot)
                    if len(matches) > 1:
                        report["conflicts"] += 1
                        continue
                    title_id = next(iter(matches), None)
                if title_id is None:
                    title = await create_title_from_snapshot(db, snapshot, SOURCE_KEY)
                    await remember_names(db, title)
                    title_id = title.id
                    report["created"] += 1
                else:
                    report["mapped"] += 1

                title = await db.get(Title, title_id)
                enforce_source_age_rating(title, snapshot)
                await _link_snapshot(db, title_id, snapshot)
                db.add(SourceTitleMapping(
                    title_id=title_id, source_key=SOURCE_KEY,
                    source_title_id=row["source_title_id"],
                    confirmed=bool(row.get("confirmed", True)),
                    metadata_snapshot=snapshot,
                ))
                await db.flush()
                identities[identity] = title_id
                local_to_prod[row["local_title_id"]] = title_id
                pending += 1
                if pending >= batch_size:
                    await db.commit()
                    pending = 0
            if pending:
                await db.commit()

            existing_candidates = {
                candidate.source_title_id: candidate
                for candidate in (await db.execute(
                    select(MwxCatalogCandidate).where(
                        MwxCatalogCandidate.source_key == SOURCE_KEY
                    )
                )).scalars().all()
            }
            for index, row in enumerate(candidate_rows, 1):
                candidate = existing_candidates.get(row["source_title_id"])
                if candidate is None:
                    candidate = MwxCatalogCandidate(
                        source_key=SOURCE_KEY,
                        source_title_id=row["source_title_id"],
                        catalog_title=row["catalog_title"],
                    )
                    db.add(candidate)
                    existing_candidates[row["source_title_id"]] = candidate
                candidate.catalog_title = row["catalog_title"]
                candidate.cover_image = row.get("cover_image")
                candidate.state = row["state"]
                candidate.attempts = row.get("attempts", 0)
                candidate.error = row.get("error")
                candidate.metadata_snapshot = row.get("snapshot")
                candidate.group_key = row.get("group_key")
                candidate.title_id = local_to_prod.get(row.get("local_title_id"))
                if candidate.state == "ambiguous" and candidate.metadata_snapshot:
                    candidate.match_ids = sorted(await matching_titles(
                        db, candidate.metadata_snapshot
                    ))
                report["candidates"] += 1
                if index % batch_size == 0:
                    await db.commit()
            await db.commit()

            if header is None:
                raise ValueError("Bundle has no header")
            cursor = await db.get(MwxCatalogCursor, SOURCE_KEY)
            if cursor is None:
                cursor = MwxCatalogCursor(source_key=SOURCE_KEY)
                db.add(cursor)
            cursor.next_page = int(header["next_page"])
            cursor.exhausted = bool(header["exhausted"])
            cursor.empty_attempts = 0
            await db.commit()
    return report


async def main(args) -> None:
    path = Path(args.path)
    report = await (export_bundle(path) if args.mode == "export"
                    else import_bundle(path, batch_size=args.batch_size))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.mode == "import" and report["conflicts"]:
        raise SystemExit(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("export", "import"))
    parser.add_argument("path")
    parser.add_argument("--batch-size", type=int, default=200)
    asyncio.run(main(parser.parse_args()))
