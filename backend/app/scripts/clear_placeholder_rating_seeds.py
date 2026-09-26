"""Take back the seeds that were a source's placeholder rather than a rating.

Manga Geko publishes `ratingValue=5, ratingCount=1, bestRating=5` on every
single title page, beside the words "After 20 chapters ratings will be
unlocked". Read at face value that normalizes to a perfect 10, and 1027 titles
in the catalogue carry it -- a full ten, from one vote that does not exist.
`MIN_RATING_VOTES` stops the parser producing any more of them; this is the
rows already written.

    docker compose exec -T backend python -m \
        app.scripts.clear_placeholder_rating_seeds --dry-run

Nothing is deleted. Each row loses the four seed columns and its
`rating_seed_checked_at`, which puts the title back in the queue the scheduled
pass drains -- so a title whose other sources do publish an aggregate gets one,
and Manga Geko now answers None and is skipped. At forty titles every ten
minutes the 1052 rows are back through within a day.

`rebuild_title_rating` has to run for every row: `titles.rating` is the
combined figure and still reads 10.0 until it does. Clearing the seed without
it would leave the wrong number on display and no way to tell where it came
from.

MangaDex is excluded, and that is the whole reason this filters on the source
rather than on the count. Its 6230 single-vote titles are genuine -- they come
through `mangadex_service.get_rating`, which reads a published statistics
endpoint and never touches the parser this repairs.
"""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import async_session
from app.models.models import Title
from app.services.chapter_providers.mwx import MIN_RATING_VOTES
from app.services.rating_aggregate import rebuild_title_rating
from app.services.rating_seed import RATING_SOURCES

# The sources whose seeds were read by `aggregate_rating_from_html`, which is
# the parser the floor was added to. Named rather than inferred from "not
# MangaDex" so that a source added later has to be considered rather than
# swept in by a negation.
PARSED_SOURCES = tuple(
    source.label for source in RATING_SOURCES if source.key != "mangadex"
)


async def clear_placeholders(
    db: AsyncSession, *, limit: int | None = None, dry_run: bool = False
) -> dict[str, int]:
    """Undo every seed below the vote floor. Returns counts per source label."""
    query = select(Title).where(
        # Above zero, because zero is not a seed: it is a title that was asked
        # about and had nothing to report, and clearing those would re-ask
        # ninety-one thousand titles for no reason.
        Title.rating_seed_count > 0,
        Title.rating_seed_count < MIN_RATING_VOTES,
        Title.rating_seed_source.in_(PARSED_SOURCES),
    ).order_by(Title.id)
    if limit is not None:
        query = query.limit(limit)
    titles = (await db.execute(query)).scalars().all()

    cleared: dict[str, int] = {}
    for title in titles:
        label = title.rating_seed_source
        cleared[label] = cleared.get(label, 0) + 1
        title.rating_seed = None
        # Zero rather than None: the column is NOT NULL with a server default
        # of 0, and zero is already what the schema means by "no seed" -- it
        # is what the 91055 titles that were asked and had nothing carry.
        title.rating_seed_count = 0
        title.rating_seed_source = None
        title.rating_seed_source_url = None
        # Back in the queue. The pass re-asks, Manga Geko answers None now,
        # and whatever other source the title has gets its turn.
        title.rating_seed_checked_at = None
        await rebuild_title_rating(db, title)
    if dry_run:
        await db.rollback()
    else:
        await db.commit()
    return cleared


async def run(limit: int | None, dry_run: bool) -> None:
    async with async_session() as db:
        cleared = await clear_placeholders(db, limit=limit, dry_run=dry_run)
    total = sum(cleared.values())
    if not total:
        print("No placeholder seeds left.")
        return
    verb = "Would clear" if dry_run else "Cleared"
    print(f"{verb} {total} seeds:")
    for label in sorted(cleared):
        print(f"  {label}: {cleared[label]}")
    if not dry_run:
        print("They are back in the rating seed queue, 40 per ten minutes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, metavar="N",
                        help="clear at most N titles, lowest id first")
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would change without writing anything")
    options = parser.parse_args()
    asyncio.run(run(options.limit, options.dry_run))
