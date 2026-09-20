"""Reader-facing proxy for Nyora page images.

The bridge is not published to the internet — it runs parsers, and exposing
`/search` or `/details` would let anyone drive them through this server. Readers
therefore fetch page images from the API they already talk to, and the backend
relays the single endpoint that has to be reachable. Bytes are streamed straight
through: nothing is written to disk or to the database.

The relaying itself is `image_proxy.stream_image`, shared with the MangaDex
page route. What stays here is the part that is Nyora's alone: the token is
the bridge's own signature over a source URL, so this endpoint never sees or
chooses a host — it hands the token back and the bridge decides.
"""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, HTTPException

from app.core.config import get_settings
from app.services.image_proxy import (
    ImagePolicy,
    UpstreamImageError,
    image_client,
    stream_image,
)
from app.services.mwx_transport import MAX_IMAGE_BYTES

router = APIRouter()
settings = get_settings()

# Signed bridge tokens are base64url payload + '.' + signature. Anything else is
# rejected here rather than pasted into a URL.
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,1024}\.[A-Za-z0-9_-]{1,64}$")

_POLICY = ImagePolicy(
    name="nyora-page",
    max_bytes=MAX_IMAGE_BYTES,
    cache_control="private, max-age=300",
    # The bridge is a service on this Compose network, so of course it
    # resolves to a private address: the public-address guard exists to stop a
    # URL from an untrusted payload reaching the internal network, and here
    # the internal address *is* the destination this route was built for.
    require_public_host=False,
    fallback_media_type="image/webp",
)

# The bridge decodes and re-encodes pages itself, so a chapter arrives as one
# connection per page. Without a ceiling a single reader opening a long
# chapter could put fifty of them on a service whose day job is parsing.
_slots = asyncio.Semaphore(settings.NYORA_IMAGE_CONCURRENCY)
_client = image_client(
    "nyora",
    connections=settings.NYORA_IMAGE_CONCURRENCY + 4,
    keepalive=settings.NYORA_IMAGE_CONCURRENCY,
    timeout=settings.NYORA_BRIDGE_TIMEOUT_SECONDS,
)


@router.get("/images/{token}")
async def nyora_image(token: str):
    if not _TOKEN.match(token):
        raise HTTPException(status_code=404, detail="Page link is not valid")
    url = f"{settings.NYORA_BRIDGE_URL.rstrip('/')}/images/{token}"
    try:
        return await stream_image(_client.get(), url, policy=_POLICY, slots=(_slots,))
    except UpstreamImageError as exc:
        # A 404 from the bridge means the signed link expired, which the reader
        # fixes by reopening the chapter; everything else is the bridge or the
        # source failing.
        if exc.status == 404:
            raise HTTPException(status_code=404, detail="Page link expired") from exc
        raise HTTPException(status_code=502, detail="Page image is unavailable") from exc
