"""Reader-facing proxy for Nyora page images.

The bridge is not published to the internet — it runs parsers, and exposing
`/search` or `/details` would let anyone drive them through this server. Readers
therefore fetch page images from the API they already talk to, and the backend
relays the single endpoint that has to be reachable. Bytes are streamed straight
through: nothing is written to disk or to the database.
"""
from __future__ import annotations

import re

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from app.core.config import get_settings

router = APIRouter()
settings = get_settings()

# Signed bridge tokens are base64url payload + '.' + signature. Anything else is
# rejected here rather than pasted into a URL.
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,1024}\.[A-Za-z0-9_-]{1,64}$")


@router.get("/images/{token}")
async def nyora_image(token: str):
    if not _TOKEN.match(token):
        raise HTTPException(status_code=404, detail="Page link is not valid")
    client = httpx.AsyncClient(timeout=settings.NYORA_BRIDGE_TIMEOUT_SECONDS)
    url = f"{settings.NYORA_BRIDGE_URL.rstrip('/')}/images/{token}"
    try:
        response = await client.send(client.build_request("GET", url), stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        raise HTTPException(status_code=502, detail="Nyora bridge is unavailable") from exc

    async def close() -> None:
        await response.aclose()
        await client.aclose()

    if response.status_code != 200:
        status = response.status_code
        await close()
        # 404 means the link expired, which the reader can fix by reopening the
        # chapter; everything else is the bridge or the source failing.
        raise HTTPException(
            status_code=404 if status == 404 else 502,
            detail="Page link expired" if status == 404 else "Page image is unavailable",
        )
    return StreamingResponse(
        response.aiter_bytes(),
        media_type=response.headers.get("content-type", "image/webp"),
        headers={"Cache-Control": "private, max-age=300"},
        background=BackgroundTask(close),
    )
