"""Force chapter refresh for one mapped MWX title."""

import argparse
import asyncio

from app.database.session import async_session
from app.services.sync_service import SyncService


async def run(title_id: int, source: str) -> None:
    if not source.startswith("mwx-"):
        raise SystemExit("Expected an MWX source key")
    async with async_session() as db:
        count = await SyncService(db).sync_title_chapters(title_id, source)
    print(f"title_id={title_id} source={source} releases={count}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("title_id", type=int)
    parser.add_argument("--source", required=True)
    args = parser.parse_args()
    asyncio.run(run(args.title_id, args.source))
