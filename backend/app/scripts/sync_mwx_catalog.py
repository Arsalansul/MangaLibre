"""Run one bounded MWX catalogue discovery and metadata-enrichment pass.

python -m app.scripts.sync_mwx_catalog [--pages-per-source 3] [--metadata-budget-per-source 200]
"""

import argparse
import asyncio
import json

from app.database.session import async_session
from app.services.mwx_catalog import enrich_mwx_metadata, sync_mwx_catalog
from app.services.redis_lock import redis_lock_manager


async def run(args) -> None:
    async with redis_lock_manager.lock("mwx-catalog-sync", ttl=900) as acquired:
        if not acquired:
            raise SystemExit("MWX catalogue sync is already running")
        async with async_session() as db:
            if args.metadata_only:
                report = {"metadata": await enrich_mwx_metadata(db, budget_per_source=args.metadata_budget_per_source)}
            else:
                report = await sync_mwx_catalog(
                    db,
                    pages_per_source=args.pages_per_source,
                    metadata_budget_per_source=args.metadata_budget_per_source,
                )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages-per-source", type=int, default=3)
    parser.add_argument("--metadata-budget-per-source", type=int, default=200)
    parser.add_argument("--metadata-only", action="store_true")
    asyncio.run(run(parser.parse_args()))
