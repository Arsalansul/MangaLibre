import asyncio
import sys

sys.path.insert(0, "/app")

from app.database.session import async_session
from app.services.sync_service import SyncService


async def main() -> None:
    async with async_session() as db:
        sync = SyncService(db)
        count = await sync.sync_popular(limit=100)
        print(f"SYNCED {count}")


if __name__ == "__main__":
    asyncio.run(main())
