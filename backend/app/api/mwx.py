"""Image proxy for enabled MWX providers only, with source-bound signed URLs."""
import asyncio
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Depends

from app.core.config import get_settings
from app.database.session import get_db
from app.models.models import SourceTitleMapping
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.mwx import MwxChapterProvider
from app.services.chapter_providers.mangabuff import MwxMangabuffProvider

router = APIRouter()
# Process-wide ceiling on third-party image traffic. Real only because the
# lifespan sizes asyncio.to_thread's pool above it (app/main.py); the default
# pool is six threads on a two-core box, which every semaphore here used to
# queue behind without knowing it.
_image_slots = asyncio.Semaphore(get_settings().MWX_IMAGE_CONCURRENCY)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def _image_budget(provider):
    """Per-source first, process-wide second -- the order is the point.

    The other way round, a task queued behind a popular source's own limit sat
    on a process-wide slot while it waited, so one busy source could hold every
    slot and no other source got served at all.
    """
    async with provider.limits.image_slots:
        async with _image_slots:
            yield


async def _fetch_image(provider, url: str, chapter: str):
    """Retry a transient CDN failure before returning a broken reader page."""
    for attempt in range(2):
        try:
            # Acquired inside the loop: holding two ceilings across the backoff
            # would queue for the source that needs them most while doing nothing.
            async with _image_budget(provider):
                return await asyncio.to_thread(provider.fetch_image, url, chapter)
        except httpx.HTTPError as exc:
            retryable = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code in {
                408, 425, 429, 500, 502, 503, 504,
            }
            if attempt or not retryable:
                raise
            await asyncio.sleep(0.25)


@router.get("/images/{token}")
async def mwx_image(token: str):
    try:
        if len(token) > 8192:
            raise ValueError("Token too long")
        data = jwt.decode(token, get_settings().SECRET_KEY, algorithms=["HS256"], audience="mwx-image",
                          options={"require_exp": True, "require_aud": True})
        provider = chapter_provider_registry.get(data["source"])
        if not isinstance(provider, (MwxChapterProvider, MwxMangabuffProvider)):
            raise ValueError("Not an enabled MWX provider")
        url, chapter = data["url"], data["chapter"]
        if not isinstance(url, str) or not isinstance(chapter, str):
            raise ValueError("Invalid page URL")
    except (JWTError, ValueError, KeyError, TypeError, LookupError):
        raise HTTPException(404, "Page link is invalid or expired")
    try:
        # No budget taken here: _fetch_image takes it per attempt, and an
        # asyncio.Semaphore is not re-entrant, so holding one here as well
        # would halve capacity and undo the ordering above.
        content, _, media_type = await _fetch_image(provider, url, chapter)
    except (httpx.HTTPError, ValueError, OSError) as exc:
        logger.warning("MWX image proxy failed for source=%s host=%s", provider.key,
                       httpx.URL(url).host, exc_info=True)
        raise HTTPException(502, "Source image is unavailable") from exc
    return Response(content, media_type=media_type,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})


@router.get("/covers/{title_id}")
async def mwx_cover(title_id: int, db: AsyncSession = Depends(get_db)):
    mappings = (await db.execute(select(SourceTitleMapping).where(
        SourceTitleMapping.title_id == title_id,
        SourceTitleMapping.source_key.like("mwx-%"),
    ))).scalars().all()
    mapping = next((row for row in mappings if (row.metadata_snapshot or {}).get("cover_image")), None)
    if mapping is None:
        raise HTTPException(404, "Cover is unavailable")
    try:
        provider = chapter_provider_registry.get(mapping.source_key)
        if not isinstance(provider, (MwxChapterProvider, MwxMangabuffProvider)):
            raise ValueError("Not an enabled MWX provider")
        cover_url = mapping.metadata_snapshot["cover_image"]
        # Covers are CDN traffic like pages are, and a cold catalogue page asks
        # for about thirty at once. MwxChapterProvider.fetch_cover passes
        # hosts=None, so this bounds the source rather than one exact host.
        async with _image_budget(provider):
            content, _, media_type = await asyncio.to_thread(
                provider.fetch_cover, cover_url, mapping.source_title_id
            )
    except (httpx.HTTPError, ValueError, OSError, KeyError, LookupError) as exc:
        raise HTTPException(502, "Source cover is unavailable") from exc
    return Response(content, media_type=media_type, headers={
        "Cache-Control": "public, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    })
