"""Схлопывает исторический словарь жанров в канонический.

The genres table grew one row per spelling: "Драма" and "драма" and "лрама"
were three genres, and the catalogue filter offered all three. This moves the
title links from every such row onto the canonical one and deletes the row it
emptied, which is the only destructive step in the vocabulary work -- run it
once, after `init_db.py` has seeded the canonical rows and their aliases.

Run with --dry-run first; it prints the same report without writing.

    docker compose exec backend python -m app.scripts.merge_genre_vocabulary --dry-run
    docker compose exec backend python -m app.scripts.merge_genre_vocabulary
"""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import delete, func, select, text

from app.database.session import async_session
from app.models.models import Genre, TitleGenre
from app.services.genre_vocabulary import CANON, MERGE, alias_key


async def merge(dry_run: bool) -> None:
    async with async_session() as db:
        rows = {genre.slug: genre for genre in (await db.execute(select(Genre))).scalars()}
        counts = dict(
            (await db.execute(
                select(TitleGenre.genre_id, func.count()).group_by(TitleGenre.genre_id)
            )).all()
        )

        missing = sorted(slug for slug in CANON if slug not in rows)
        if missing:
            raise SystemExit(
                "Канонические строки отсутствуют, сначала init_db.py: " + ", ".join(missing)
            )

        # Anything the map does not name is a row written after the map was, and
        # merging blind would throw away links. Stop and let a human extend it.
        unknown = sorted(
            slug for slug in rows
            if slug not in CANON and slug not in MERGE and alias_key(slug) not in {
                alias_key(key) for key in MERGE
            }
        )
        if unknown:
            raise SystemExit(
                "Строки вне словаря, добавьте их в genre_vocabulary.py: " + ", ".join(unknown)
            )

        moved_links = 0
        dropped_rows = 0
        for slug, targets in sorted(MERGE.items(), key=lambda item: item[0]):
            source = rows.get(slug)
            if source is None:
                continue
            links = counts.get(source.id, 0)
            print(
                "%-26s %6d -> %s" % (slug, links, ", ".join(targets))
            )
            if not dry_run:
                for target in targets:
                    # A title can already wear the canonical genre; the join
                    # table is keyed by the pair, so let the conflict drop it.
                    await db.execute(text("""
                        INSERT INTO title_genres (title_id, genre_id)
                        SELECT title_id, :target FROM title_genres WHERE genre_id = :source
                        ON CONFLICT DO NOTHING
                    """), {"target": rows[target].id, "source": source.id})
                await db.execute(delete(TitleGenre).where(TitleGenre.genre_id == source.id))
                await db.execute(delete(Genre).where(Genre.id == source.id))
            moved_links += links
            dropped_rows += 1

        if not dry_run:
            # `name` was whatever spelling founded the row, so half the table
            # read English on a Russian site. It is the Russian label now, and
            # the English one lives in its own column.
            await db.flush()
            for slug, (_kind, name_ru, _name_en) in CANON.items():
                rows[slug].name = name_ru
            await db.commit()

        print(
            "\n%s: %d строк удалено, %d связей перенесено, остаётся %d"
            % ("Разбор" if dry_run else "Готово", dropped_rows, moved_links, len(CANON))
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="только показать, ничего не менять")
    asyncio.run(merge(parser.parse_args().dry_run))


if __name__ == "__main__":
    main()
