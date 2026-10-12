"""Run a resumable ReManga catalogue import without touching other sources.

Examples:
  python -m app.scripts.sync_remanga_catalog --pages 10 --metadata-budget 200
  python -m app.scripts.sync_remanga_catalog --catalog-until-exhausted --metadata-only
"""

import argparse
import asyncio
import json
import time

from sqlalchemy import func, select

from app.database.session import async_session
from app.models.models import MwxCatalogCandidate, MwxCatalogCursor
from app.services.mwx_catalog import discover_mwx_catalog, enrich_mwx_metadata
from app.services.redis_lock import redis_lock_manager


SOURCE_KEY = "mwx-remanga"


async def candidate_counts(db) -> dict[str, int]:
    rows = (await db.execute(
        select(MwxCatalogCandidate.state, func.count(MwxCatalogCandidate.id))
        .where(MwxCatalogCandidate.source_key == SOURCE_KEY)
        .group_by(MwxCatalogCandidate.state)
    )).all()
    return {state: count for state, count in rows}


async def run(args) -> None:
    started = time.monotonic()
    try:
        lock_name = "mwx-catalog-metadata" if args.metadata_only else "mwx-remanga-bootstrap"
        async with redis_lock_manager.lock(lock_name, ttl=900) as acquired:
            if not acquired:
                raise SystemExit("ReManga bootstrap is already running")

            discovery = []
            if not args.metadata_only:
                while True:
                    async with async_session() as db:
                        report = await discover_mwx_catalog(
                            db,
                            pages_per_source=args.pages,
                            source_keys={SOURCE_KEY},
                        )
                        cursor = await db.get(MwxCatalogCursor, SOURCE_KEY)
                        discovery.append(report)
                        exhausted = bool(cursor and cursor.exhausted)
                    print(json.dumps({"discovery": report}, ensure_ascii=False), flush=True)
                    if not args.catalog_until_exhausted or exhausted:
                        break
                    # EOF needs two empty passes by design; failures stay visible
                    # and are retried instead of silently truncating the catalogue.
                    if report["sources_failed"] and not (cursor and cursor.next_page > 1):
                        break
                    if report["sources_failed"]:
                        print(json.dumps({
                            "retry_in_seconds": args.retry_delay,
                            "cursor": cursor.next_page if cursor else None,
                        }), flush=True)
                        await asyncio.sleep(args.retry_delay)

            metadata = None
            if not args.discovery_only and args.metadata_budget > 0:
                metadata_runs = []
                while True:
                    async with async_session() as db:
                        metadata = await enrich_mwx_metadata(
                            db,
                            budget_per_source=args.metadata_budget,
                            source_keys={SOURCE_KEY},
                            source_delay_seconds=args.metadata_delay,
                            per_source_fetch_concurrency=args.metadata_concurrency,
                        )
                    metadata_runs.append(metadata)
                    print(json.dumps({"metadata": metadata}, ensure_ascii=False), flush=True)
                    if not args.metadata_until_empty or metadata["selected"] == 0:
                        break

            async with async_session() as db:
                counts = await candidate_counts(db)
                cursor = await db.get(MwxCatalogCursor, SOURCE_KEY)
                position = None if cursor is None else {
                    "next_page": cursor.next_page,
                    "exhausted": cursor.exhausted,
                }

        print(json.dumps({
            "source": SOURCE_KEY,
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "cursor": position,
            "candidate_states": counts,
            "metadata": metadata,
        }, ensure_ascii=False, indent=2))
    finally:
        await redis_lock_manager.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=int, default=10,
                        help="catalogue pages per committed discovery batch")
    parser.add_argument("--metadata-budget", type=int, default=200,
                        help="detail records to process in this run")
    parser.add_argument("--metadata-delay", type=float, default=1.0,
                        help="minimum pause between ReManga detail requests")
    parser.add_argument("--metadata-concurrency", type=int, default=1,
                        help="parallel ReManga detail requests per batch")
    parser.add_argument("--metadata-until-empty", action="store_true",
                        help="keep committing metadata batches until the queue is empty")
    parser.add_argument("--catalog-until-exhausted", action="store_true",
                        help="walk all catalogue pages, committing every batch")
    parser.add_argument("--retry-delay", type=float, default=60,
                        help="pause before retrying a rate-limited catalogue batch")
    parser.add_argument("--metadata-only", action="store_true")
    parser.add_argument("--discovery-only", action="store_true")
    asyncio.run(run(parser.parse_args()))
