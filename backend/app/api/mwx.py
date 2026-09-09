"""Image proxy for enabled MWX providers only, with source-bound signed URLs."""
import asyncio

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from jose import JWTError, jwt

from app.core.config import get_settings
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.mwx import MwxChapterProvider
from app.services.chapter_providers.mangabuff import MwxMangabuffProvider

router = APIRouter()
_image_slots = asyncio.Semaphore(8)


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
            if isinstance(provider, MwxChapterProvider):
                async with provider._limit:
                    content, _, media_type = await asyncio.to_thread(provider.fetch_image, url, chapter)
            else:
                content, _, media_type = await asyncio.to_thread(provider.fetch_image, url, chapter)
    except (httpx.HTTPError, ValueError, OSError) as exc:
        raise HTTPException(502, "Source image is unavailable") from exc
    return Response(content, media_type=media_type,
                    headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"})
