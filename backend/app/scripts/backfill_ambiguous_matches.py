"""Bring the ambiguity queue up to what the current rules would have recorded.

Rows queued before this evidence was kept hold their candidate ids inside the
error text, hold no ranking at all, and are filed one per source rather than
one per work. Recompute all three once, so drawing a page of the queue stays a
lookup instead of a scan over every title, and so a question the matcher can
now answer on its own stops waiting for an administrator:

    docker compose exec -T backend python -m app.scripts.backfill_ambiguous_matches

Rows queued before any metadata was kept cannot be scored at all: there is
nothing to compare but the name that caused the collision, and an administrator
opening them sees an almost empty card. `--refetch-blind` hands them back to the
import pass, which asks the source again and either decides them outright or
queues them with the evidence attached. It costs one request per row, so it is
asked for rather than assumed.
"""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.database.session import async_session
from app.models.models import MwxCatalogCandidate, Title
from app.services.title_match import (
    author_index_for, confident_leader, group_key_for, match_local_titles, rank_matches, title_names,
)


async def run(refetch_blind: bool) -> None:
    async with async_session() as db:
        rows = (await db.execute(select(MwxCatalogCandidate).where(
            MwxCatalogCandidate.state == "ambiguous",
        ))).scalars().all()
        if not rows:
            print("Nothing to backfill.")
            return
        titles = (await db.execute(
            select(Title).options(selectinload(Title.authors))
        )).scalars().all()
        name_index: dict[str, set[int]] = {}
        for title in titles:
            for name in title_names(title):
                name_index.setdefault(name, set()).add(title.id)
        authors_by_title = author_index_for(titles)

        def recorded_ids(row: MwxCatalogCandidate) -> list[int]:
            if row.match_ids:
                return [int(value) for value in row.match_ids]
            if row.error and row.error.startswith("multiple exact title matches:"):
                return [int(v) for v in row.error.rsplit(":", 1)[1].split(",") if v.isdigit()]
            snapshot = row.metadata_snapshot or {"alt_titles": [row.catalog_title], "authors": []}
            return sorted(match_local_titles(snapshot, name_index, authors_by_title))

        by_row = {row.id: recorded_ids(row) for row in rows}
        # Only the titles the queue actually argues about, with the fields the
        # score reads. Loading genres for the whole catalogue to rank a few
        # thousand rows is minutes of work for nothing.
        wanted = {title_id for ids in by_row.values() for title_id in ids}
        scorable = {}
        if wanted:
            scorable = {title.id: title for title in (await db.execute(
                select(Title).where(Title.id.in_(wanted))
                .options(selectinload(Title.genres), selectinload(Title.authors))
            )).scalars()}

        ranked_count = resolved = decided = blind = 0
        for row in rows:
            # Ids the catalogue no longer has are not candidates. Merging two
            # duplicate rows into one is exactly what ends a dispute, and the
            # queue has to notice that rather than keep offering a deleted id.
            ids = [title_id for title_id in by_row[row.id] if title_id in scorable]
            row.group_key = group_key_for(row.metadata_snapshot, row.catalog_title)
            # A row the current rules no longer find ambiguous was queued by the
            # old ones. Hand it back to the import pass rather than asking an
            # administrator to decide a question that has one answer.
            if len(ids) < 2:
                row.state, row.error, row.match_ids, row.match_scores = "pending", None, None, None
                resolved += 1
                continue
            if not row.metadata_snapshot:
                blind += 1
                if refetch_blind:
                    row.state, row.error, row.match_ids, row.match_scores = "pending", None, None, None
                else:
                    row.match_ids = ids
                continue
            ranked = rank_matches(row.metadata_snapshot, [scorable[title_id] for title_id in ids])
            if confident_leader(ranked) is not None:
                # The import pass applies it: it is the one place that also
                # writes the mapping, the genres and the authors.
                row.state, row.error, row.match_ids, row.match_scores = "pending", None, None, None
                decided += 1
                continue
            row.match_ids = [match.title_id for match in ranked] or ids
            row.match_scores = [match.as_dict() for match in ranked]
            ranked_count += 1
        await db.commit()
        print(f"Ranked {ranked_count} candidates, requeued {resolved} no longer ambiguous "
              f"and {decided} the score now decides.")
        print(f"{blind} rows carry no metadata to score"
              + (" and were handed back to the import pass." if refetch_blind
                 else "; pass --refetch-blind to have the sources asked again."))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refetch-blind", action="store_true",
                        help="requeue rows that hold no metadata so the import pass fetches it")
    asyncio.run(run(parser.parse_args().refetch_blind))
