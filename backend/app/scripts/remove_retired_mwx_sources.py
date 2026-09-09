"""Remove database rows belonging to MWX adapters removed from the manifest."""

import asyncio
import json

from sqlalchemy import delete, select

from app.database.session import async_session
from app.models.models import SourceRelease, SourceTitleMapping


RETIRED = (
    "mwx-baozimh", "mwx-mangachan", "mwx-mangafox", "mwx-mangahub_cc",
    "mwx-ranobe-me", "mwx-ranobelib", "mwx-ranobes", "mwx-ruranobe",
    "mwx-works-novel",
)


async def run():
    async with async_session() as db:
        mapping_ids = (await db.execute(
            select(SourceTitleMapping.id).where(SourceTitleMapping.source_key.in_(RETIRED))
        )).scalars().all()
        release_ids = (await db.execute(
            select(SourceRelease.id).where(SourceRelease.source_key.in_(RETIRED))
        )).scalars().all()
        await db.execute(delete(SourceRelease).where(SourceRelease.source_key.in_(RETIRED)))
        await db.execute(delete(SourceTitleMapping).where(SourceTitleMapping.source_key.in_(RETIRED)))
        await db.commit()
        print(json.dumps({"mappings_removed": len(mapping_ids), "releases_removed": len(release_ids)}))


if __name__ == "__main__":
    asyncio.run(run())
