"""MangaDex chapter pages, relayed instead of hot-linked.

The provider used to hand the reader's browser the At-Home URL it got back --
`https://cmdxxx.mangadex.network/data/<hash>/<file>` -- which made every page
of every chapter a request the reader's own connection made to a third party.
Two things were wrong with that. The reader is exposed to a host this site
does not control, and the URL is ephemeral: MangaDex hands out a node for
roughly fifteen minutes, so a page list cached for longer, a reopened tab or
a slow reader all end up asking a node that has stopped answering.

So the public URL holds only the two parts that never expire -- the chapter id
and the file name -- and the node is looked up here, per request, behind the
short At-Home cache the service already keeps. Nothing ephemeral is ever
written into a link a browser might keep.

The file name is not a path this endpoint will fetch; it is a key that has to
appear in the chapter's own manifest before anything is fetched at all. That
is what stops this being an open proxy: there is no URL a caller can ask for
that MangaDex did not already list as a page of that chapter.
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid

import httpx
from fastapi import APIRouter, HTTPException

from app.core.config import get_settings
from app.services.image_proxy import (
    ImagePolicy,
    UpstreamImageError,
    image_client,
    stream_image,
)
from app.services.mangadex_service import mangadex_service

logger = logging.getLogger(__name__)
router = APIRouter()

settings = get_settings()

# The shape MangaDex uses: a hash, a dash, an index, an extension. Matched
# rather than trusted -- the name is checked against the chapter manifest
# below, and this only keeps anything strange out of the string that gets
# pasted into a URL.
_PAGE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_CHAPTER_HASH = re.compile(r"^[0-9a-f]{1,128}$")
# At-Home nodes are community-run but always answer on one of these. An
# unexpected host means the payload is not what this endpoint thinks it is,
# and becomes a logged 502 rather than a fetch.
_NODE_DOMAINS = ("mangadex.network", "mangadex.org")

_POLICY = ImagePolicy(
    name="mangadex-page",
    max_bytes=settings.MANGADEX_IMAGE_MAX_BYTES,
    # The same five minutes every other page route uses. This URL would
    # tolerate far more -- the file name carries a content hash, so the bytes
    # behind a given chapter id and file name cannot change -- but chapter
    # images are not ours to leave sitting on a reader's disk for a day, and
    # one rule for all three page routes is one rule to remember. `private`
    # keeps nginx and any intermediary out of it either way; what little
    # caching there is belongs to the reader's own browser and to the minutes
    # they spend on a single chapter.
    cache_control="private, max-age=300",
    require_public_host=True,
    # Some At-Home nodes answer with application/octet-stream. The pages are
    # JPEG (the /data/ set; /data-saver/ is WebP and is not used here).
    fallback_media_type="image/jpeg",
)

_slots = asyncio.Semaphore(settings.MANGADEX_IMAGE_CONCURRENCY)
_client = image_client(
    "mangadex",
    # Slightly above the ceiling, so a connection being retired never makes a
    # request that holds a slot wait for a socket as well.
    connections=settings.MANGADEX_IMAGE_CONCURRENCY + 4,
    keepalive=settings.MANGADEX_IMAGE_CONCURRENCY,
)


def _page_url(payload: dict, file_name: str) -> str:
    """Resolve one file name against the chapter's own At-Home manifest."""
    base_url = payload.get("baseUrl") or ""
    chapter = payload.get("chapter") or {}
    content_hash = chapter.get("hash") or ""
    data = chapter.get("data") or []

    if not isinstance(data, list) or not isinstance(content_hash, str):
        raise UpstreamImageError(502, "Chapter source is unavailable")
    if not _CHAPTER_HASH.match(content_hash):
        logger.warning("MangaDex returned an unusable chapter hash")
        raise UpstreamImageError(502, "Chapter source is unavailable")

    host = httpx.URL(base_url).host.lower() if base_url else ""
    if not host or not any(host == d or host.endswith("." + d) for d in _NODE_DOMAINS):
        logger.warning("MangaDex At-Home offered an unexpected node: %r", host)
        raise UpstreamImageError(502, "Chapter source is unavailable")

    if file_name not in data:
        # Not in the manifest, so this site never offered it. 404, not 403:
        # the caller learns the page does not exist and nothing else, and a
        # chapter whose pages were renumbered upstream degrades the same way
        # as one that was deleted.
        raise UpstreamImageError(404, "Page is unavailable")

    return f"{base_url.rstrip('/')}/data/{content_hash}/{file_name}"


@router.get("/images/{chapter_id}/{file_name}")
async def mangadex_page(chapter_id: str, file_name: str):
    try:
        uuid.UUID(chapter_id)
    except ValueError:
        raise HTTPException(404, "Page is unavailable")
    # Belt and braces with the pattern above, which already excludes "/" and
    # a leading dot: a name is a manifest key, never a path fragment.
    if ".." in file_name or not _PAGE_FILE.match(file_name):
        raise HTTPException(404, "Page is unavailable")

    try:
        payload = await mangadex_service.get_chapter_pages(chapter_id)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (404, 410):
            raise HTTPException(404, "Page is unavailable") from exc
        logger.warning("MangaDex At-Home refused %s: %s", chapter_id, exc)
        raise HTTPException(502, "Chapter source is unavailable") from exc
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("MangaDex At-Home lookup failed for %s: %s", chapter_id, exc)
        raise HTTPException(502, "Chapter source is unavailable") from exc

    try:
        url = _page_url(payload if isinstance(payload, dict) else {}, file_name)
        return await stream_image(
            _client.get(),
            url,
            policy=_POLICY,
            slots=(_slots,),
            headers={"Accept": "image/*", "User-Agent": settings.APP_NAME},
        )
    except UpstreamImageError as exc:
        raise exc.as_http() from exc
