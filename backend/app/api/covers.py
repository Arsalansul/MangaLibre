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
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Optional

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from app.core.config import get_settings

logger = logging.getLogger(__name__)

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

_client: Optional[httpx.AsyncClient] = None
_client_lock = asyncio.Lock()


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        async with _client_lock:
            if _client is None:
                _client = httpx.AsyncClient(
                    base_url=get_settings().MANGADEX_UPLOADS_URL.rstrip("/"),
                    timeout=20.0,
                    follow_redirects=False,
                    headers={
                        "Accept": "image/avif,image/webp,image/*",
                        "User-Agent": get_settings().APP_NAME,
                    },
                )
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


@router.get("/mangadex/{manga_id}/{file_name}")
async def mangadex_cover(manga_id: str, file_name: str):
    try:
        uuid.UUID(manga_id)
    except ValueError:
        raise HTTPException(404, "Cover is unavailable")
    if not _COVER_FILE.match(file_name):
        raise HTTPException(404, "Cover is unavailable")

    try:
        client = await _get_client()
        async with _fetch_slots:
            upstream = await client.get(f"/covers/{manga_id}/{file_name}")
    except httpx.HTTPError as exc:
        logger.warning("Cover fetch failed for %s/%s: %s", manga_id, file_name, exc)
        raise HTTPException(502, "Cover source is unavailable") from exc

    if upstream.status_code != 200:
        # 404 upstream is a cover MangaDex has replaced; anything else is their
        # outage. Neither is worth a body of its own.
        raise HTTPException(404 if upstream.status_code == 404 else 502, "Cover is unavailable")
    if len(upstream.content) > _MAX_COVER_BYTES:
        raise HTTPException(502, "Cover is unavailable")

    media_type = upstream.headers.get("Content-Type", "")
    if not media_type.startswith("image/"):
        raise HTTPException(502, "Cover is unavailable")

    return Response(
        upstream.content,
        media_type=media_type,
        headers={
            # The file name is the cover's own UUID, so a changed cover is a
            # changed URL and this body never becomes stale.
            "Cache-Control": "public, max-age=2592000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )
