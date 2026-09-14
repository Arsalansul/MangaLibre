"""Image proxy for enabled MWX providers only, with source-bound signed URLs."""
import asyncio
import logging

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
_image_slots = asyncio.Semaphore(8)
logger = logging.getLogger(__name__)


async def _fetch_image(provider, url: str, chapter: str):
    """Retry a transient CDN failure before returning a broken reader page."""
    for attempt in range(2):
        try:
            if isinstance(provider, MwxChapterProvider):
                async with provider._limit:
                    return await asyncio.to_thread(provider.fetch_image, url, chapter)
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
        async with _image_slots:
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
        async with _image_slots:
            content, _, media_type = await asyncio.to_thread(
                provider.fetch_cover, cover_url, mapping.source_title_id
            )
    except (httpx.HTTPError, ValueError, OSError, KeyError, LookupError) as exc:
        raise HTTPException(502, "Source cover is unavailable") from exc
    return Response(content, media_type=media_type, headers={
        "Cache-Control": "public, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    })
