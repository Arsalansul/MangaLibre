"""Build the shared home shelves away from reader requests.

The cold path deliberately remains the old cheap query: a reader may briefly
see an empty title after Redis has been lost, but never pays for chapter
discovery.  This worker walks the ranking in shelf-sized pages, keeps only
locally readable titles, and publishes a complete list with one Redis SET.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import time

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
    display_size: int
    pool_size: int
    pinned_size: int
    order_column: object
    rotating_lead: bool = False


ROTATION_SECONDS = 2 * 60 * 60
WARM_TIMEOUT_SECONDS = 2 * 60
POPULAR = ShelfSpec("home-shelf:popular:v2", 10, 30, 2, Title.rating, True)
NEW = ShelfSpec("home-shelf:new:v2", 12, 36, 4, Title.created_at)
SHELVES = (POPULAR, NEW)


def _valid_pool(value: object, spec: ShelfSpec) -> list[int] | None:
    if not isinstance(value, list) or len(value) < spec.pool_size:
        return None
    if any(not isinstance(item, int) or isinstance(item, bool) for item in value):
        return None
    pool = value[:spec.pool_size]
    if len(set(pool)) != len(pool):
        return None
    return pool


def rotated_shelf_ids(
    spec: ShelfSpec,
    pool: list[int],
    *,
    bucket: int | None = None,
) -> list[int]:
    """Return one stable global view of a ranked pool for a two-hour window."""
    pinned = pool[:spec.pinned_size]
    tail = pool[spec.pinned_size:]
    rotating_size = spec.display_size - len(pinned)
    if rotating_size <= 0 or not tail:
        return pinned[:spec.display_size]
    if bucket is None:
        bucket = int(time.time() // ROTATION_SECONDS)
    start = (bucket * rotating_size) % len(tail)
    rotated = tail[start:] + tail[:start]
    selected = rotated[:rotating_size]
    if spec.rotating_lead and selected:
        # The anonymous home hero uses the first popular title. Keep the true
        # rating leaders on the shelf, but let its visual lead rotate too.
        return selected[:1] + pinned + selected[1:]
    return pinned + selected


async def cached_shelf_ids(spec: ShelfSpec, limit: int) -> tuple[bool, list[int] | None]:
    available, value = await catalog_cache.get(spec.key)
    pool = _valid_pool(value, spec)
    if pool is None:
        return available, None
    return available, rotated_shelf_ids(spec, pool)[:limit]


async def build_shelf(db: AsyncSession, spec: ShelfSpec) -> list[int]:
    selected: list[int] = []
    batch = 0
    # A ranked page is cheap to transfer but expensive to sort repeatedly.
    # Read a bounded window large enough for sparse readable titles, then move
    # to the next window only when necessary. This stays background-only.
    batch_size = max(spec.display_size, spec.pool_size * 6)
    while len(selected) < spec.pool_size:
        rows = await db.execute(
            select(Title.id, Title.chapter_counts_by_language)
            .where(
                public_title_clause(),
                Title.cover_image.isnot(None),
                func.length(func.trim(Title.cover_image)) > 0,
            )
            .order_by(spec.order_column.desc(), Title.id.desc())
            .offset(batch * batch_size)
            .limit(batch_size)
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
        if len(selected) >= spec.pool_size:
            return selected[:spec.pool_size]
    return selected


async def refresh_home_shelves(db: AsyncSession) -> dict[str, int]:
    report: dict[str, int] = {}
    for spec in SHELVES:
        title_ids = await build_shelf(db, spec)
        # Never replace a known-good full shelf with a partial result. The cold
        # route remains available when no successful value has existed yet.
        if len(title_ids) == spec.pool_size:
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
                _valid_pool(value, spec) is not None
                for spec, (_, value) in zip(SHELVES, reads)
            ):
                return
            async with asyncio.timeout(WARM_TIMEOUT_SECONDS):
                async with background_session() as db:
                    await refresh_home_shelves(db)
        except TimeoutError:
            logger.warning(
                "On-demand home shelf warmup reached its %s-second deadline; "
                "cached shelves remain unchanged",
                WARM_TIMEOUT_SECONDS,
            )
        except Exception:
            # A response has already been sent. The scheduler will retry and
            # the old cache, if any, is intentionally left untouched.
            logger.exception("On-demand home shelf warmup failed")
