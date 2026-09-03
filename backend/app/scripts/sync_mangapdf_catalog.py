"""Safely map and synchronize exact MangaPDF catalog matches.

Only one-to-one normalized title matches are accepted. Existing confirmed
MangaPDF mappings are preserved, and ambiguous names are reported and skipped.
"""
from __future__ import annotations

import asyncio
import logging
import re

from sqlalchemy import select

from app.database.session import async_session
from app.models.models import SourceTitleMapping, Title
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.mangapdf import MangaPdfChapterProvider
from app.services.sync_service import SyncService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def normalize_title(value: str) -> str:
    return re.sub(r"\s+", " ", value.casefold()).strip()


def title_names(title: Title) -> set[str]:
    names = {title.title}
    if isinstance(title.localized_titles, dict):
        names.update(value for value in title.localized_titles.values() if isinstance(value, str))
    if isinstance(title.alt_titles, list):
        names.update(value for value in title.alt_titles if isinstance(value, str))
    return {normalize_title(name) for name in names if normalize_title(name)}


async def main() -> None:
    provider = chapter_provider_registry.get("mangapdf")
    if not isinstance(provider, MangaPdfChapterProvider):
        raise RuntimeError("MangaPDF provider is not configured")

    catalog = await provider.list_catalog()
    logger.info("Downloaded %s MangaPDF catalog entries", len(catalog))

    async with async_session() as db:
        rows = (await db.execute(select(Title))).scalars().all()
        local_by_name: dict[str, set[int]] = {}
        for title in rows:
            for name in title_names(title):
                local_by_name.setdefault(name, set()).add(title.id)

        existing = (await db.execute(
            select(SourceTitleMapping).where(SourceTitleMapping.source_key == "mangapdf")
        )).scalars().all()
        mapped_title_ids = {mapping.title_id for mapping in existing}
        mapped_source_ids = {mapping.source_title_id for mapping in existing}

        pending: list[tuple[int, str, str]] = []
        ambiguous = 0
        for candidate in catalog:
            if candidate.source_id in mapped_source_ids:
                continue
            matched_ids = local_by_name.get(normalize_title(candidate.title), set())
            if len(matched_ids) != 1:
                ambiguous += int(bool(matched_ids))
                continue
            title_id = next(iter(matched_ids))
            if title_id in mapped_title_ids:
                continue
            pending.append((title_id, candidate.source_id, candidate.title))
            mapped_title_ids.add(title_id)

        for title_id, source_id, _ in pending:
            db.add(SourceTitleMapping(
                title_id=title_id,
                source_key="mangapdf",
                source_title_id=source_id,
                confirmed=True,
            ))
        await db.commit()
        logger.info("Mapped %s exact unique titles; skipped %s ambiguous names", len(pending), ambiguous)

        synced = 0
        failed = 0
        for index, (title_id, _, source_title) in enumerate(pending, start=1):
            try:
                count = await SyncService(db).sync_title_chapters(title_id, "mangapdf")
                synced += 1
                logger.info("[%s/%s] title_id=%s %r: %s releases", index, len(pending), title_id, source_title, count)
            except Exception:
                failed += 1
                await db.rollback()
                logger.exception("[%s/%s] Failed title_id=%s %r", index, len(pending), title_id, source_title)
        logger.info("Finished: mapped=%s synced=%s failed=%s", len(pending), synced, failed)

    await provider.close()


if __name__ == "__main__":
    asyncio.run(main())
