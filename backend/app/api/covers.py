"""Proxy for the covers this catalogue borrows from MangaDex.

Covers are the one image the catalogue cannot do without: a grid of titles with
no covers is not a browsable catalogue. Serving them through this route rather
than linking uploads.mangadex.org directly means a visitor who cannot reach
MangaDex still sees them, and that the visitor's browser is not sent to a host
this site does not control.

Only the exact shape MangaDex uses is accepted, so this cannot be turned into an
open proxy for arbitrary URLs: a manga id that parses as a UUID, and a file name
that is itself a UUID plus the extension and optional thumbnail suffix the API
hands out (`<uuid>.jpg`, `<uuid>.png.256.jpg`).

The transfer is `image_proxy.stream_image`. It used to be a buffered read with
a size check after it, which is the one shape a size limit cannot take: by the
time `len(content)` was compared against the ceiling, the whole body had
already been pulled into this process.
"""
from __future__ import annotations

import asyncio
import re
import uuid

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.database.session import async_session
from app.models.models import Title
from app.services.content_moderation import public_title_clause
from app.services.image_proxy import (
    ImagePolicy,
    UpstreamImageError,
    image_client,
    stream_image,
)

router = APIRouter()

_COVER_FILE = re.compile(
    r"^[0-9a-fA-F-]{36}\.(?:jpg|jpeg|png|gif)(?:\.(?:256|512)\.jpg)?$"
)
# A 256px cover is tens of kilobytes and a full-size one a couple of megabytes.
# The ceiling is here so a surprise on the other end cannot be streamed into
# this process's memory unbounded.
_MAX_COVER_BYTES = 8 * 1024 * 1024
# Concurrency ceiling for upstream fetches. A cold catalogue page asks for ~30
# covers at once, and every one of them is a request MangaDex did not ask for.
_fetch_slots = asyncio.Semaphore(16)

_POLICY = ImagePolicy(
    name="mangadex-cover",
    max_bytes=_MAX_COVER_BYTES,
    # The file name is the cover's own UUID, so a changed cover is a changed
    # URL and this body never becomes stale. Public, unlike the page routes:
    # a cover is the same bytes for every visitor and nginx caches it for a
    # week, which is what keeps a cold catalogue page off MangaDex entirely.
    cache_control="public, max-age=2592000, immutable",
    # No fallback: uploads.mangadex.org always labels its covers, and a reply
    # that does not is not a reply this route should be relaying.
    fallback_media_type=None,
)

_client = image_client("mangadex-covers", connections=20, keepalive=16, timeout=20.0)


@router.get("/mangadex/{manga_id}/{file_name}")
async def mangadex_cover(manga_id: str, file_name: str):
    return await mangadex_cover_response(manga_id, file_name, require_public=True)


async def mangadex_cover_response(
    manga_id: str,
    file_name: str,
    *,
    require_public: bool,
):
    try:
        uuid.UUID(manga_id)
    except ValueError:
        raise HTTPException(404, "Cover is unavailable")
    if not _COVER_FILE.match(file_name):
        raise HTTPException(404, "Cover is unavailable")
    if require_public:
        async with async_session() as db:
            visible = await db.scalar(select(Title.id).where(
                Title.mangadex_id == manga_id,
                public_title_clause(),
            ))
        if not visible:
            raise HTTPException(404, "Cover is unavailable")

    settings = get_settings()
    url = f"{settings.MANGADEX_UPLOADS_URL.rstrip('/')}/covers/{manga_id}/{file_name}"
    try:
        return await stream_image(
            _client.get(),
            url,
            policy=_POLICY,
            slots=(_fetch_slots,),
            headers={
                "Accept": "image/avif,image/webp,image/*",
                "User-Agent": settings.APP_NAME,
            },
        )
    except UpstreamImageError as exc:
        # 404 upstream is a cover MangaDex has replaced; anything else is their
        # outage. Neither is worth a body of its own, and the message stays the
        # one this route has always sent.
        raise HTTPException(exc.status, "Cover is unavailable") from exc
