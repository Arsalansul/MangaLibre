"""Resumably initialize public ratings from the highest-priority mapping."""

import argparse
import asyncio
import json
import logging

from sqlalchemy import func, select

from app.database.session import async_session
from app.models.models import Title
from app.services.chapter_providers import chapter_provider_registry
from app.services.mangadex_service import mangadex_service
from app.services.rating_seed import RatingSeedImporter
from app.services.redis_lock import redis_lock_manager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def run(interval: float, limit: int | None) -> None:
    async with redis_lock_manager.lock("rating-seed-import", ttl=60) as acquired:
        if not acquired:
            raise SystemExit("Rating seed import is already running")
        importer = RatingSeedImporter(interval=interval)
        processed = seeded = 0
        while limit is None or processed < limit:
            async with async_session() as db:
                result = await importer.process_next(db)
            if result is None:
                break
            processed += 1
            seeded += int(result["seeded"])
            if processed == 1 or processed % 100 == 0:
                async with async_session() as db:
                    remaining = await db.scalar(select(func.count()).select_from(Title).where(
                        Title.rating_seed_checked_at.is_(None)
                    ))
                logger.info("rating seed progress: %s", json.dumps({
                    "processed": processed, "seeded": seeded, "remaining": remaining,
                    "last_title_id": result["title_id"],
                }))
        logger.info("rating seed finished: processed=%s seeded=%s", processed, seeded)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=float, default=0.5)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    try:
        await run(args.interval, args.limit)
    finally:
        await chapter_provider_registry.close_all()
        await mangadex_service.close()
        await redis_lock_manager.close()


if __name__ == "__main__":
    asyncio.run(main())
