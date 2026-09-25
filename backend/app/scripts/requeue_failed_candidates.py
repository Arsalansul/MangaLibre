"""Hand candidates back to the metadata pass once the reason they failed is gone.

A candidate that fails three times is parked in `failed` and never looked at
again -- the enrichment pass only ever selects `pending` and `retry`. That is
the right default when the source is at fault, and the wrong one when we were:
the 151 nyora-mangafreak rows carrying `не описывает тайтл` all failed because
the bridge leaves the title field empty and we refused the answer, which the
provider now accepts. Nothing in the queue notices that a defect was repaired,
so this says so once:

    docker compose exec -T backend python -m app.scripts.requeue_failed_candidates \
        --source-prefix nyora- --error-contains "не описывает тайтл" --dry-run

`attempts` is reset along with the state, and that is the whole point of a
script rather than the admin requeue at `admin.py:450`: a row handed back with
three attempts already spent fails permanently on its first error, however
transient. `error` is cleared for the same reason -- left in place it reads as
the verdict on a run that has not happened yet.

Deliberately narrow. Both filters must be given, because "requeue everything
that ever failed" is not a repair, it is 1337 rows of network timeouts and
parser defects asked again at ~1.5 s each -- enough on its own to push a
metadata pass past its five-minute window.
"""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import async_session
from app.models.models import MwxCatalogCandidate


async def requeue(
    db: AsyncSession,
    *,
    source_prefix: str,
    error_contains: str,
    limit: int | None = None,
    dry_run: bool = False,
) -> dict[str, int]:
    """Move matching `failed` rows back to `pending`. Returns counts per source."""
    query = select(MwxCatalogCandidate).where(
        MwxCatalogCandidate.state == "failed",
        MwxCatalogCandidate.source_key.startswith(source_prefix),
        MwxCatalogCandidate.error.contains(error_contains),
    ).order_by(MwxCatalogCandidate.id)
    if limit is not None:
        query = query.limit(limit)
    rows = (await db.execute(query)).scalars().all()

    moved: dict[str, int] = {}
    for row in rows:
        row.state = "pending"
        row.attempts = 0
        row.error = None
        moved[row.source_key] = moved.get(row.source_key, 0) + 1
    if dry_run:
        await db.rollback()
    else:
        await db.commit()
    return moved


async def run(source_prefix: str, error_contains: str, limit: int | None, dry_run: bool) -> None:
    async with async_session() as db:
        moved = await requeue(
            db,
            source_prefix=source_prefix,
            error_contains=error_contains,
            limit=limit,
            dry_run=dry_run,
        )
    total = sum(moved.values())
    if not total:
        print("Nothing matched.")
        return
    verb = "Would requeue" if dry_run else "Requeued"
    print(f"{verb} {total} candidates:")
    for source_key in sorted(moved):
        print(f"  {source_key}: {moved[source_key]}")
    if not dry_run:
        # Worth saying: the pass takes them in its own time and its own budget,
        # so the counters do not move the moment this returns.
        print("They go back into the next metadata pass, 200 per source per run.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-prefix", required=True,
                        help="only candidates whose source_key starts with this")
    parser.add_argument("--error-contains", required=True,
                        help="only candidates whose recorded error contains this text")
    parser.add_argument("--limit", type=int, default=None, metavar="N",
                        help="requeue at most N rows, oldest first")
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would move without writing anything")
    options = parser.parse_args()
    asyncio.run(run(options.source_prefix, options.error_contains, options.limit, options.dry_run))
