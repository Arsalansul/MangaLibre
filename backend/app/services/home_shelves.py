"""Build the shared home shelves away from reader requests.

The cold path deliberately remains the old cheap query: a reader may briefly
see an empty title after Redis has been lost, but never pays for chapter
discovery.  This worker walks the ranking in shelf-sized pages, keeps only
locally readable titles, and publishes a complete list with one Redis SET.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import background_session
from app.models.models import Title
from app.services.catalog_cache import catalog_cache
from app.services.content_moderation import public_title_clause
from app.services.redis_lock import redis_lock_manager

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ShelfSpec:
    key: str
    size: int
    order_column: object


POPULAR = ShelfSpec("home-shelf:popular:v1", 10, Title.rating)
NEW = ShelfSpec("home-shelf:new:v1", 12, Title.created_at)
SHELVES = (POPULAR, NEW)


def _valid_ids(value: object, limit: int) -> list[int] | None:
    if not isinstance(value, list) or len(value) < limit:
        return None
    if any(not isinstance(item, int) or isinstance(item, bool) for item in value):
        return None
    return value[:limit]


async def cached_shelf_ids(spec: ShelfSpec, limit: int) -> tuple[bool, list[int] | None]:
    available, value = await catalog_cache.get(spec.key)
    return available, _valid_ids(value, limit)


async def build_shelf(db: AsyncSession, spec: ShelfSpec) -> list[int]:
    selected: list[int] = []
    batch = 0
    while len(selected) < spec.size:
        rows = await db.execute(
            select(Title.id, Title.chapter_counts_by_language)
            .where(
                public_title_clause(),
                Title.cover_image.isnot(None),
                func.length(func.trim(Title.cover_image)) > 0,
            )
            .order_by(spec.order_column.desc(), Title.id.desc())
            .offset(batch * spec.size)
            .limit(spec.size)
        )
        candidates = rows.all()
        if not candidates:
            break
        selected.extend(
            title_id for title_id, counts in candidates
            if isinstance(counts, dict) and any(
                isinstance(count, (int, float)) and not isinstance(count, bool) and count > 0
                for count in counts.values()
            )
        )
        batch += 1
        if len(selected) >= spec.size:
            return selected[:spec.size]
    return selected


async def refresh_home_shelves(db: AsyncSession) -> dict[str, int]:
    report: dict[str, int] = {}
    for spec in SHELVES:
        title_ids = await build_shelf(db, spec)
        # Never replace a known-good full shelf with a partial result. The cold
        # route remains available when no successful value has existed yet.
        if len(title_ids) == spec.size:
            await catalog_cache.set(spec.key, title_ids)
        report[spec.key] = len(title_ids)
    return report


async def warm_home_shelves() -> None:
    """Warm a true Redis miss after returning the cold response."""
    async with redis_lock_manager.lock("home-shelf-refresh", ttl=180) as acquired:
        if not acquired:
            return
        try:
            reads = [await catalog_cache.get(spec.key) for spec in SHELVES]
            if any(not available for available, _ in reads):
                return
            if all(
                _valid_ids(value, spec.size) is not None
                for spec, (_, value) in zip(SHELVES, reads)
            ):
                return
            async with background_session() as db:
                await refresh_home_shelves(db)
        except Exception:
            # A response has already been sent. The scheduler will retry and
            # the old cache, if any, is intentionally left untouched.
            logger.exception("On-demand home shelf warmup failed")
