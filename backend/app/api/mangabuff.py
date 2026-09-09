"""Signed, bounded image proxy for the Mangabuff provider."""
import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from jose import JWTError, jwt

from app.core.config import get_settings
from app.services.chapter_providers.mangabuff import HEADERS, MAX_IMAGE_BYTES, validate_url

router = APIRouter()
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}


@router.get("/images/{token}")
async def mangabuff_image(token: str):
    try:
        if len(token) > 4096:
            raise ValueError("Token too long")
        payload = jwt.decode(token, get_settings().SECRET_KEY, algorithms=["HS256"],
                             audience="mangabuff-image", options={"require_exp": True, "require_aud": True})
        url = validate_url(payload["url"], image=True)
    except (JWTError, ValueError, KeyError, TypeError):
        raise HTTPException(404, "Page link is invalid or expired")
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, headers=HEADERS) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                media_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                if media_type not in IMAGE_TYPES:
                    raise HTTPException(502, "Source did not return an image")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_IMAGE_BYTES:
                        raise HTTPException(502, "Source image is too large")
                if not data:
                    raise HTTPException(502, "Source image is empty")
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Mangabuff image is unavailable") from exc
    return Response(bytes(data), media_type=media_type, headers={
        "Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
    })
