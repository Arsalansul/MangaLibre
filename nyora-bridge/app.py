"""A deliberately narrow bridge to whitelisted Nyora sources.

The service owns the native parsers and proxies page images so MangaLibre never
runs them itself nor stores image bytes. Only sources with a registered provider
are reachable; everything else stays behind the discovery endpoints used to vet
them.
"""
from __future__ import annotations

import asyncio
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from nyora import Nyora


def serialize(value: Any) -> Any:
    if is_dataclass(value):
        return {key: serialize(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [serialize(item) for item in value]
    return value


@asynccontextmanager
async def lifespan(app: FastAPI):
    # AsyncNyora requires an independently managed helper URL. The synchronous
    # client starts its bundled helper itself, so isolate its blocking calls in
    # threads while the bridge remains fully asynchronous to its callers.
    client = await asyncio.to_thread(Nyora)
    await asyncio.to_thread(client.__enter__)
    app.state.client = client
    try:
        yield
    finally:
        await asyncio.to_thread(client.__exit__, None, None, None)


app = FastAPI(title="MangaLibre Nyora bridge", version="0.1.0", lifespan=lifespan)

# Nyora returns page URLs served by its local helper (127.0.0.1 inside this
# container). They cannot be handed to a browser directly. Keep a short-lived
# opaque reference instead of exposing arbitrary helper URLs or storing images.
_page_urls: dict[str, tuple[float, str]] = {}
_PAGE_URL_TTL_SECONDS = 15 * 60


def _page_token(helper_url: str) -> str:
    now = time.monotonic()
    expired = [token for token, (until, _) in _page_urls.items() if until <= now]
    for token in expired:
        _page_urls.pop(token, None)
    token = secrets.token_urlsafe(24)
    _page_urls[token] = (now + _PAGE_URL_TTL_SECONDS, helper_url)
    return token


def _is_helper_image_url(url: str) -> bool:
    parsed = httpx.URL(url)
    return parsed.scheme == "http" and parsed.host == "127.0.0.1" and parsed.path == "/image"


@app.get("/health")
async def health():
    try:
        result = await asyncio.to_thread(app.state.client.health)
        return {"status": "ok", "nyora": serialize(result)}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Nyora unavailable: {exc}") from exc


@app.get("/sources")
async def sources(query: str | None = Query(None, max_length=100)):
    try:
        items = await asyncio.to_thread(app.state.client.sources.catalog)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not list Nyora sources: {exc}") from exc
    if query:
        needle = query.casefold().strip()
        items = [item for item in items if needle in str(getattr(item, "id", "")).casefold() or needle in str(getattr(item, "name", "")).casefold()]
    return {"total": len(items), "items": serialize(items)}


@app.post("/sources/{source_id}/install")
async def install_source(source_id: str):
    """Install one parser for evaluation; never expose it to MangaLibre yet."""
    try:
        result = await asyncio.to_thread(app.state.client.sources.install, source_id)
        return {"source_id": source_id, "result": serialize(result)}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nyora source install failed: {exc}") from exc


@app.get("/search")
async def search(
    source_id: str = Query(..., min_length=1, max_length=200),
    query: str = Query(..., min_length=1, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    try:
        result = await asyncio.to_thread(
            app.state.client.manga.search, source_id, query, page=page
        )
        return serialize(result)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nyora search failed: {exc}") from exc


@app.get("/details")
async def details(
    source_id: str = Query(..., min_length=1, max_length=200),
    url: str = Query(..., min_length=1, max_length=2000),
):
    try:
        result = await asyncio.to_thread(app.state.client.manga.details, source_id, url)
        return serialize(result)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nyora details failed: {exc}") from exc


@app.get("/pages")
async def pages(
    source_id: str = Query(..., min_length=1, max_length=200),
    chapter_url: str = Query(..., min_length=1, max_length=2000),
    branch: str | None = Query(None, max_length=200),
):
    try:
        result = await asyncio.to_thread(
            app.state.client.manga.pages, source_id, chapter_url, branch=branch
        )
        page_urls = []
        for page in serialize(result):
            helper_url = page.get("url") if isinstance(page, dict) else None
            if isinstance(helper_url, str) and _is_helper_image_url(helper_url):
                page_urls.append(f"/images/{_page_token(helper_url)}")
        return {"pages": page_urls}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nyora pages failed: {exc}") from exc


@app.get("/images/{token}")
async def image(token: str):
    """Stream one Nyora helper image without persisting it on MangaLibre."""
    # Readable until the TTL runs out rather than once: a browser refetches a
    # page image on reload, retry or a second tab, and a one-shot token turns
    # those into a broken reader.
    item = _page_urls.get(token)
    if item is not None and item[0] <= time.monotonic():
        _page_urls.pop(token, None)
        item = None
    if item is None or not _is_helper_image_url(item[1]):
        raise HTTPException(status_code=404, detail="Page link expired")
    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            response = await client.get(item[1])
            response.raise_for_status()
            content_type = response.headers.get("content-type", "image/webp")
            return Response(
                content=response.content,
                media_type=content_type,
                headers={"Cache-Control": "private, max-age=300"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Nyora image failed: {exc}") from exc
