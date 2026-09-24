"""A deliberately narrow bridge to whitelisted Nyora sources.

The service owns the native parsers and proxies page images so MangaLibre never
runs them itself nor stores image bytes. Only sources with a registered provider
are reachable; everything else stays behind the discovery endpoints used to vet
them.

Nothing here is meant to face the internet: MangaLibre reaches it over the
Compose network and readers reach the image proxy through the backend API. The
published port is bound to the loopback interface for exactly that reason.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from nyora import Nyora
from nyora.errors import NyoraTransportError
from nyora.helper import HelperProcess
from starlette.background import BackgroundTask

logger = logging.getLogger("nyora-bridge")


def serialize(value: Any) -> Any:
    if is_dataclass(value):
        return {key: serialize(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [serialize(item) for item in value]
    return value


def _load_token_secret() -> bytes:
    """The key page tokens are signed with, stable across bridge restarts.

    Readers keep a chapter open for far longer than a redeploy takes, so a key
    generated per process would break every already delivered page URL. The
    environment wins; otherwise the key is kept in the cache volume, which
    outlives the container.
    """
    configured = os.environ.get("NYORA_BRIDGE_SECRET")
    if configured:
        return configured.encode()
    path = Path(os.environ.get("NYORA_BRIDGE_STATE_DIR", "/root/.cache/nyora")) / "token-secret"
    try:
        if path.exists():
            return path.read_bytes()
        path.parent.mkdir(parents=True, exist_ok=True)
        secret = secrets.token_bytes(32)
        path.write_bytes(secret)
        path.chmod(0o600)
        return secret
    except OSError:
        # Without a writable cache the bridge still works; only the promise that
        # open chapters survive a restart is lost, so say so out loud.
        logger.warning(
            "Cannot persist the page-token key at %s; tokens will not survive a restart",
            path,
            exc_info=True,
        )
        return secrets.token_bytes(32)


def _parser_concurrency() -> int:
    """How many parser runs may be in flight at once.

    Four by default, and the number is about this container rather than about
    any source: every call goes through one synchronous `Nyora` client talking
    to one `HelperProcess`, so the parsers are not really parallel past the
    point where that process is busy. Without a ceiling the queue simply moves
    into the default thread pool, where it is invisible and unbounded -- a
    catalogue sweep firing a hundred `/details` at the bridge would hold a
    hundred threads waiting on one helper.

    Four rather than two because `/pages` is on the reader's path: someone
    opening a chapter asks the bridge for its page list, and that request waits
    here behind whatever a sweep is doing.
    """
    try:
        configured = int(os.environ.get("NYORA_BRIDGE_CONCURRENCY", "4"))
    except ValueError:
        logger.warning(
            "NYORA_BRIDGE_CONCURRENCY is not a number; using 4",
        )
        return 4
    # A zero would wedge every parser call forever, and a negative number is
    # rejected outright by `Semaphore`. Neither is worth a failed start.
    return max(1, configured)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # AsyncNyora requires an independently managed helper URL. The synchronous
    # client starts its bundled helper itself, so isolate its blocking calls in
    # threads while the bridge remains fully asynchronous to its callers.
    client = await asyncio.to_thread(_new_owned_client)
    app.state.client = client
    app.state.client_restart_lock = asyncio.Lock()
    # Built here and not at import time: a semaphore binds to the loop that
    # first contends on it, and the loop that matters is the one serving
    # requests.
    app.state.parser_slots = asyncio.Semaphore(_parser_concurrency())
    app.state.token_secret = _load_token_secret()
    app.state.http = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
    try:
        yield
    finally:
        await app.state.http.aclose()
        await asyncio.to_thread(client.__exit__, None, None, None)


app = FastAPI(title="MangaLibre Nyora bridge", version="0.1.0", lifespan=lifespan)


def _sdk_version() -> str | None:
    """The installed `nyora`, or None if the metadata is not there to read.

    None rather than an exception: a health check that fails because it could
    not name a version would turn a reporting detail into an outage.
    """
    try:
        return version("nyora")
    except PackageNotFoundError:
        return None


def _new_owned_client() -> Nyora:
    """Start a fresh helper even when auto-discovery finds a stale port file."""
    helper = HelperProcess()
    helper.start()
    try:
        return Nyora(helper=helper)
    except Exception:
        helper.stop()
        raise


async def _restart_dead_client(failed_client: Nyora) -> Nyora:
    """Replace a helper that died while the long-lived bridge stayed up."""
    async with app.state.client_restart_lock:
        # Another request may already have recovered the process while this
        # request was waiting for the lock.
        if app.state.client is not failed_client:
            return app.state.client
        replacement = await asyncio.to_thread(_new_owned_client)
        try:
            await asyncio.to_thread(replacement.health)
        except Exception:
            await asyncio.to_thread(replacement.close)
            raise
        app.state.client = replacement
        await asyncio.to_thread(failed_client.close)
        logger.warning("Restarted the unavailable Nyora helper process")
        return replacement


async def _call_nyora(operation):
    """Run an SDK call and retry it once after a dead helper is replaced.

    The one door to the parsers, which is why the ceiling is here and nowhere
    else. `/images/{token}` deliberately stays outside it: that route streams
    bytes through `app.state.http` without touching the helper client, and
    putting it under the same ceiling would park a reader with an open chapter
    behind a catalogue sweep.

    A helper restart happens inside the slot rather than around it, so the
    order is always slot then `client_restart_lock` and never the reverse.
    Holding the slot across the restart is the point: the waiters behind it
    have nothing to talk to until the replacement answers `health`.

    Consequence worth knowing: `/health` comes through here too, so a bridge
    with every slot busy answers its own healthcheck slowly. That is the
    honest report -- the parser really is unavailable -- but it means a long
    enough sweep can colour the container unhealthy without anything being
    broken.
    """
    async with app.state.parser_slots:
        client = app.state.client
        try:
            return await asyncio.to_thread(operation, client)
        except NyoraTransportError:
            client = await _restart_dead_client(client)
            return await asyncio.to_thread(operation, client)

# Nyora serves page images from its bundled helper on 127.0.0.1 inside this
# container, on a port that changes with every restart. A browser cannot be
# handed such a URL, and handing it an arbitrary one would turn the bridge into
# an open proxy. Pages are therefore referenced by a signed token carrying only
# the helper's path and query; the host is rebuilt from the live helper at fetch
# time, so a restart keeps already delivered tokens working.
_PAGE_TOKEN_TTL_SECONDS = 6 * 60 * 60


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _sign(payload: bytes) -> str:
    return _b64(hmac.new(app.state.token_secret, payload, hashlib.sha256).digest()[:16])


def _page_token(helper_url: str) -> str:
    reference = httpx.URL(helper_url).raw_path.decode()
    payload = f"{int(time.time()) + _PAGE_TOKEN_TTL_SECONDS}:{reference}".encode()
    return f"{_b64(payload)}.{_sign(payload)}"


def _helper_url_from_token(token: str) -> str:
    encoded, separator, signature = token.partition(".")
    if not separator:
        raise HTTPException(status_code=404, detail="Page link is not valid")
    try:
        payload = _unb64(encoded)
        expires_at, _, reference = payload.decode().partition(":")
        deadline = int(expires_at)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=404, detail="Page link is not valid") from exc
    if not hmac.compare_digest(signature, _sign(payload)):
        raise HTTPException(status_code=404, detail="Page link is not valid")
    if deadline <= time.time():
        raise HTTPException(status_code=404, detail="Page link expired")
    url = f"{str(app.state.client.base_url).rstrip('/')}{reference}"
    if not _is_helper_image_url(url):
        raise HTTPException(status_code=502, detail="Nyora helper is not reachable locally")
    return url


def _is_helper_image_url(url: str) -> bool:
    parsed = httpx.URL(url)
    return parsed.scheme == "http" and parsed.host == "127.0.0.1" and parsed.path == "/image"


@app.get("/health")
async def health():
    """Whether the parser answers, and which SDK is answering.

    The version is here because nothing else says it. The bridge's own
    `version` is a 0.1.0 that has never moved, the SDK appears in no response,
    and the only way to find out what an image is running has been to `exec`
    into it. The contract with the SDK is its field names, so "which one is
    this" is the first question of any investigation into a title that stopped
    matching -- and the first line of the report on any upgrade.
    """
    try:
        result = await _call_nyora(lambda client: client.health())
        return {"status": "ok", "nyora": serialize(result), "sdk": _sdk_version()}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Nyora unavailable: {exc}") from exc


@app.get("/sources")
async def sources(query: str | None = Query(None, max_length=100)):
    try:
        items = await _call_nyora(lambda client: client.sources.catalog())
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
        result = await _call_nyora(lambda client: client.sources.install(source_id))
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
        result = await _call_nyora(
            lambda client: client.manga.search(source_id, query, page=page)
        )
        return serialize(result)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nyora search failed: {exc}") from exc


@app.get("/popular")
async def popular(
    source_id: str = Query(..., min_length=1, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    """Browse a source without a query.

    Plenty of parsers answer a text search with nothing at all -- the site has
    no search, or the parser only filters a listing -- so a source cannot be
    judged unusable on an empty search alone.
    """
    try:
        result = await _call_nyora(
            lambda client: client.manga.popular(source_id, page=page)
        )
        return serialize(result)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nyora listing failed: {exc}") from exc


@app.get("/latest")
async def latest(
    source_id: str = Query(..., min_length=1, max_length=200),
    page: int = Query(1, ge=1, le=100),
):
    """The source's updates feed, which is not its popular listing.

    Measured on three sources: the two listings overlap by 0, 0 and 3 entries.
    A catalogue walk wants /popular -- it names what the source carries; a
    release walk wants this one -- it names what the source just published.
    """
    try:
        result = await _call_nyora(
            lambda client: client.manga.latest(source_id, page=page)
        )
        return serialize(result)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nyora latest failed: {exc}") from exc


@app.get("/details")
async def details(
    source_id: str = Query(..., min_length=1, max_length=200),
    url: str = Query(..., min_length=1, max_length=2000),
):
    try:
        result = await _call_nyora(lambda client: client.manga.details(source_id, url))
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
        result = await _call_nyora(
            lambda client: client.manga.pages(source_id, chapter_url, branch=branch)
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
    url = _helper_url_from_token(token)
    client: httpx.AsyncClient = app.state.http
    try:
        response = await client.send(client.build_request("GET", url), stream=True)
    except httpx.HTTPError as exc:
        # Transport errors often carry an empty message (a bare timeout, say),
        # so name the class too or the log says nothing at all.
        raise HTTPException(
            status_code=502,
            detail=f"Nyora image failed: {type(exc).__name__}: {exc}".rstrip(": "),
        ) from exc
    if response.status_code != 200:
        # The source CDN refusing us (403 from a bot filter, say) is upstream
        # news, not a bridge failure; report it without buffering the body.
        await response.aclose()
        raise HTTPException(
            status_code=502,
            detail=f"Nyora image failed: helper returned {response.status_code}",
        )
    return StreamingResponse(
        response.aiter_bytes(),
        media_type=response.headers.get("content-type", "image/webp"),
        headers={"Cache-Control": "private, max-age=300"},
        background=BackgroundTask(response.aclose),
    )
