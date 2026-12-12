"""Preview or restore missing genres, one bounded source batch at a time."""
import argparse
import asyncio
import json

from app.database.session import async_session
from app.services.chapter_providers import chapter_provider_registry
from app.services.genre_repair import SOURCES, candidates, restore


async def run(args):
    async with async_session() as db:
        rows = await candidates(db, args.source, args.after_id, args.limit, args.title_id)
    provider = chapter_provider_registry.get(args.source)
    failed = 0
    for mapping_id, title_id, url in rows:
        try:
            # No database connection is held across upstream HTTP requests.
            snapshot = (await provider.catalog_metadata(url)).snapshot
            async with async_session() as db:
                result = await restore(db, mapping_id, args.source, url, snapshot)
                if args.write:
                    await db.commit()
                else:
                    await db.rollback()
            print(json.dumps({"mapping_id": mapping_id, "title_id": title_id,
                              "write": args.write, **result}, ensure_ascii=False), flush=True)
        except Exception as exc:
            failed += 1
            print(json.dumps({"mapping_id": mapping_id, "title_id": title_id,
                              "error_type": type(exc).__name__}), flush=True)
        await asyncio.sleep(1)
    print(json.dumps({"processed": len(rows), "failed": failed,
                      "last_mapping_id": rows[-1][0] if rows else args.after_id}), flush=True)
    return bool(failed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=SOURCES, required=True)
    parser.add_argument("--limit", type=int, choices=range(1, 501), default=20, metavar="1..500")
    parser.add_argument("--after-id", type=int, default=0)
    parser.add_argument("--title-id", type=int)
    parser.add_argument("--write", action="store_true", help="Commit; default previews and rolls back")
    raise SystemExit(asyncio.run(run(parser.parse_args())))
