"""Refresh MWX metadata, then force chapter refresh for every MWX mapping."""

import asyncio
import argparse
import json

from sqlalchemy import select

from app.database.session import async_session
from app.models.models import SourceTitleMapping
from app.services.chapter_providers import chapter_provider_registry
from app.services.mwx_metadata import is_mwx_provider, refresh_mwx_metadata
from app.services.mwx_catalog import sync_mwx_catalog
from app.services.redis_lock import redis_lock_manager
from app.services.sync_service import SyncService


async def run(args):
    async with redis_lock_manager.lock("mwx-catalog-sync", ttl=900) as acquired:
        if not acquired:
            raise SystemExit("MWX sync is already running")
        async with async_session() as db:
            catalog = await sync_mwx_catalog(
                db, pages_per_source=args.catalog_pages,
                metadata_budget_per_source=args.metadata_budget_per_source,
            )
            metadata = await refresh_mwx_metadata(db)
            mappings = (await db.execute(select(SourceTitleMapping))).scalars().all()
            chapter_report = {"synced": 0, "failed": []}
            sync = SyncService(db)
            for mapping in mappings:
                try:
                    provider = chapter_provider_registry.get(mapping.source_key)
                except LookupError:
                    continue
                if not is_mwx_provider(provider):
                    continue
                try:
                    await sync.sync_title_chapters(mapping.title_id, mapping.source_key)
                    chapter_report["synced"] += 1
                except Exception as exc:
                    await db.rollback()
                    chapter_report["failed"].append({
                        "source": mapping.source_key,
                        "title_id": mapping.title_id,
                        "error": str(exc),
                    })
            print(json.dumps({"catalog": catalog, "metadata": metadata, "chapters": chapter_report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    async def main():
        try:
            parser = argparse.ArgumentParser(description=__doc__)
            parser.add_argument("--catalog-pages", type=int, default=1)
            parser.add_argument("--metadata-budget-per-source", type=int, default=200)
            await run(parser.parse_args())
        finally:
            await chapter_provider_registry.close_all()
            await redis_lock_manager.close()

    asyncio.run(main())
