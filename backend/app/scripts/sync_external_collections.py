"""Import ReManga collections and explicitly named public MangaDex lists."""

import argparse
import asyncio
from dataclasses import asdict
import json

from app.database.session import async_session
from app.services.external_collections import import_mangadex_list, import_remanga_collections


async def run(args) -> None:
    async with async_session() as db:
        results = []
        if args.remanga:
            results.extend(await import_remanga_collections(db, max_pages=args.remanga_pages))
        for value in args.mangadex_list:
            results.append(await import_mangadex_list(db, value))
        print(json.dumps([asdict(result) for result in results], ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--remanga", action="store_true", help="Import published ReManga collections")
    parser.add_argument("--remanga-pages", type=int, default=None, help="Limit ReManga pages (for a trial run)")
    parser.add_argument("--mangadex-list", action="append", default=[], help="Public MangaDex list URL or UUID")
    args = parser.parse_args()
    if not args.remanga and not args.mangadex_list:
        parser.error("choose --remanga and/or --mangadex-list")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
