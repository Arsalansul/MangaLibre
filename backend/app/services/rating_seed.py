from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import SourceTitleMapping, Title
from app.services.chapter_providers import chapter_provider_registry
from app.services.mangadex_service import mangadex_service
from app.services.rating_aggregate import rebuild_title_rating
from app.services.content_rating import PUBLIC_VALUES

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RatingSource:
    key: str
    label: str


RATING_SOURCES = (
    RatingSource("mangadex", "MangaDex"),
    RatingSource("mwx-mangabuff", "MangaBuff"),
    RatingSource("mwx-mangapoisk", "MangaPoisk"),
    RatingSource("mwx-mangarawclub", "Manga Geko"),
    RatingSource("mwx-yaoipoisk", "YaoiPoisk"),
    RatingSource("mwx-seimanga", "SeiManga"),
)
SOURCE_BY_KEY = {source.key: source for source in RATING_SOURCES}


class RatingSeedImporter:
    def __init__(self, interval: float = 0.5):
        self.interval = max(interval, 0.0)
        self._last_request_at = 0.0

    async def _pace(self) -> None:
        loop = asyncio.get_running_loop()
        delay = self.interval - (loop.time() - self._last_request_at)
        if delay > 0:
            await asyncio.sleep(delay)
        self._last_request_at = loop.time()

    async def _fetch(self, mapping: SourceTitleMapping) -> tuple[float, int] | None:
        await self._pace()
        if mapping.source_key == "mangadex":
            return await mangadex_service.get_rating(mapping.source_title_id)
        provider = chapter_provider_registry.get(mapping.source_key)
        get_rating = getattr(provider, "get_rating", None)
        if get_rating is None:
            return None
        return await get_rating(mapping.source_title_id)

    async def process_next(self, db: AsyncSession) -> dict | None:
        title = await db.scalar(
            select(Title)
            .where(
                Title.rating_seed_checked_at.is_(None),
                Title.content_rating.in_(PUBLIC_VALUES),
            )
            .order_by(Title.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if title is None:
            return None

        mappings = (await db.scalars(
            select(SourceTitleMapping).where(
                SourceTitleMapping.title_id == title.id,
                SourceTitleMapping.source_key.in_(SOURCE_BY_KEY),
            )
        )).all()
        by_source = {mapping.source_key: mapping for mapping in mappings}
        failures: list[str] = []
        selected = None
        selected_mapping = None
        for source in RATING_SOURCES:
            mapping = by_source.get(source.key)
            if mapping is None:
                continue
            try:
                rating = await self._fetch(mapping)
            except Exception as exc:
                failures.append(f"{source.key}: {type(exc).__name__}: {exc}")
                logger.warning("Rating seed failed title_id=%s source=%s: %s", title.id, source.key, exc)
                continue
            if rating is not None:
                selected = (source, rating)
                selected_mapping = mapping
                break

        title.rating_seed_checked_at = datetime.now(timezone.utc)
        if selected is not None and selected_mapping is not None:
            source, (value, count) = selected
            title.rating_seed = value
            title.rating_seed_count = count
            title.rating_seed_source = source.label
            title.rating_seed_source_url = (
                f"https://mangadex.org/title/{selected_mapping.source_title_id}"
                if source.key == "mangadex" else selected_mapping.source_title_id
            )
            await rebuild_title_rating(db, title)
        await db.commit()
        return {
            "title_id": title.id,
            "seeded": selected is not None,
            "source": selected[0].label if selected else None,
            "failures": failures,
        }


async def seed_ratings(db: AsyncSession, *, budget: int, interval: float = 0.5) -> dict:
    """Ask about up to `budget` titles that have never been asked about.

    The loop itself is what `app/scripts/seed_ratings.py` has always run; the
    scheduled pass holds the number and this holds the mechanism, the same
    split `sweep_sources` and `reconcile_name_keys` are written to.

    One importer for the whole tick, not one per title. The pacing lives on the
    instance, in `_last_request_at`, so a fresh importer per title would pace
    nothing at all and a tick would become `budget` requests as fast as the
    sources answer.

    Nothing is rolled back if this stops early: `process_next` commits each
    title on its own, so a tick that runs out of time keeps every stamp it
    earned and the next one resumes behind it.
    """
    importer = RatingSeedImporter(interval=interval)
    report = {"checked": 0, "seeded": 0}
    for _ in range(budget):
        result = await importer.process_next(db)
        if result is None:
            break
        report["checked"] += 1
        report["seeded"] += int(result["seeded"])
    return report
