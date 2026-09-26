"""One policy for every image this site relays.

Four routes grew their own answers to the same four questions -- how many
upstream fetches may run at once, how many bytes one of them may return, what
Content-Type reaches the browser, and what a failure looks like -- and they
answered them four different ways. `/api/covers/` checked the size after
downloading the whole body, so the limit bounded nothing it was meant to
bound. `/api/nyora/images/` had no ceiling at all and built a fresh client,
with a fresh TLS handshake, for every page of every chapter. `/api/mwx/images/`
had both, plus a retry, plus a two-level budget. Adding MangaDex pages as a
fifth independent implementation is how a codebase ends up with five different
wrong answers instead of one right one.

The answers live here now. Each route supplies an `ImagePolicy` and keeps only
the part that is genuinely its own: how it proves the URL it is about to fetch
is one this site meant to serve. That part cannot be shared, and unifying it
would be the one change here with a security cost -- it is the whole defence
against becoming an open proxy, and every source proves it differently. A
bridge-signed token, a JWT this process minted, a file name checked against
the source's own manifest: three unrelated arguments that happen to end in the
same job. Everything after the proof is that job.

Two transfer shapes, chosen by how far the upstream is trusted:

* `stream_image` passes bytes straight through and takes the Content-Type from
  the response head, for upstreams whose identity TLS already established --
  this site's own bridge, MangaDex's own CDN.
* MWX keeps `mwx_transport.fetch_public_async`, which buffers the body and
  re-decodes it with Pillow so that a scraped host cannot make this origin
  serve a document labelled as an image. Eighteen third-party sites is a
  different trust question, and the answer costs memory the streaming path
  does not spend. It uses the budget, the headers and the error vocabulary
  here; only the transfer differs.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from typing import Sequence
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from fastapi.responses import Response, StreamingResponse

from app.core.config import get_settings
from app.services.mwx_transport import IMAGE_TYPES, SourceImageClient, check_public_dns_async

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ImagePolicy:
    """What one route lets an upstream image do.

    `name` only ever reaches a log line. Everything else is enforced.
    """

    name: str
    max_bytes: int
    cache_control: str
    # Rejects an upstream that resolves to a private address before the
    # connection is opened. Off for the Nyora bridge, which *is* a private
    # address: it is a service on this Compose network and reaching it is the
    # entire point of that route.
    require_public_host: bool = True
    # Served when the upstream sends no Content-Type, or the uselessly generic
    # one. `None` makes either of those a failure instead of a guess.
    fallback_media_type: str | None = None
    # What an upstream 404 or 410 becomes. 404 by default because a link this
    # site can no longer serve is not an outage -- and because 404 is the one
    # of the two that nginx is told to hold, so a permanently missing image
    # costs one upstream request per ten minutes rather than one per visitor.
    missing_status: int = 404
    accepted_types: frozenset[str] = field(
        default_factory=lambda: IMAGE_TYPES | {"application/octet-stream"}
    )


class UpstreamImageError(Exception):
    """A refusal that already knows which status the visitor should see.

    Routes raise and catch this instead of each deciding again what a dead CDN
    means, which is how `/api/covers/` and `/api/mwx/covers/` ended up
    answering the same condition with different codes.
    """

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail

    def as_http(self) -> HTTPException:
        return HTTPException(self.status, self.detail)


@asynccontextmanager
async def image_budget(*slots: asyncio.Semaphore):
    """Acquire concurrency ceilings in the order given, narrowest first.

    The order is the caller's to choose and it matters: a task queued behind a
    popular source's own limit must not already hold a process-wide slot while
    it waits, or one busy source holds every slot and no other source is
    served at all. Pass the per-source semaphore before the process-wide one.
    """
    async with AsyncExitStack() as stack:
        for slot in slots:
            await stack.enter_async_context(slot)
        yield


def _safe_host(url: str) -> str:
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


def _accepted_head(response: httpx.Response, policy: ImagePolicy) -> str:
    """Everything decided from the response head, before a byte of body."""
    if response.status_code in (404, 410):
        raise UpstreamImageError(policy.missing_status, "Image is unavailable")
    if response.status_code != 200:
        # Includes redirects: the clients here are built with
        # follow_redirects=False, because following one would let an upstream
        # choose the next host this process connects to.
        logger.warning(
            "%s: upstream %s answered %s", policy.name, _safe_host(str(response.url)),
            response.status_code,
        )
        raise UpstreamImageError(502, "Image source is unavailable")

    media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in policy.accepted_types:
        # What the upstream claimed to send is operator information; the
        # visitor gets a status and nothing else.
        logger.warning("%s: upstream sent %r, not an image", policy.name, media_type)
        raise UpstreamImageError(502, "Image source is unavailable")
    if media_type in ("", "application/octet-stream"):
        if policy.fallback_media_type is None:
            logger.warning("%s: upstream would not say what it sent", policy.name)
            raise UpstreamImageError(502, "Image source is unavailable")
        media_type = policy.fallback_media_type

    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > policy.max_bytes:
        logger.warning(
            "%s: upstream declared %s bytes, over the %s limit",
            policy.name, declared, policy.max_bytes,
        )
        raise UpstreamImageError(502, "Image source is unavailable")
    return media_type


def _headers(policy: ImagePolicy) -> dict[str, str]:
    """Nothing from the upstream reaches the visitor except the bytes.

    Constructing the header set rather than filtering one means an upstream
    Set-Cookie, Server or Link cannot be forgotten about: the only way a
    header gets out is by being written here.
    """
    return {
        "Cache-Control": policy.cache_control,
        # The media type was decided above and must not be re-guessed by the
        # browser from content this origin did not author.
        "X-Content-Type-Options": "nosniff",
    }


async def stream_image(
    client: httpx.AsyncClient,
    url: str,
    *,
    policy: ImagePolicy,
    slots: Sequence[asyncio.Semaphore] = (),
    headers: dict[str, str] | None = None,
) -> StreamingResponse:
    """Relay one upstream image without holding it in memory.

    The concurrency slots are held until the last byte leaves rather than
    until the response head arrives. A ceiling released at the head would
    bound how many fetches are *starting*, which is not the thing that costs
    egress; the release happens in the generator's `finally`, which Starlette
    runs on a client disconnect as well as on a complete response.
    """
    if policy.require_public_host:
        # Before the connection, not after: this guard exists to stop the
        # process being talked into reaching something on its own network.
        try:
            await check_public_dns_async(url)
        except (OSError, ValueError) as exc:
            logger.warning("%s: %s did not resolve to a public address: %s",
                           policy.name, _safe_host(url), exc)
            raise UpstreamImageError(502, "Image source is unavailable") from exc

    stack = AsyncExitStack()
    await stack.__aenter__()
    try:
        for slot in slots:
            await stack.enter_async_context(slot)
        try:
            response = await stack.enter_async_context(
                client.stream("GET", url, headers=headers or {})
            )
        except httpx.HTTPError as exc:
            logger.warning("%s: %s failed: %s", policy.name, _safe_host(url), exc)
            raise UpstreamImageError(502, "Image source is unavailable") from exc
        media_type = _accepted_head(response, policy)
    except BaseException:
        await stack.aclose()
        raise

    async def body():
        sent = 0
        try:
            async for chunk in response.aiter_bytes():
                sent += len(chunk)
                if sent > policy.max_bytes:
                    # The head is already on the wire, so there is no status
                    # left to change: the transfer stops short and the reader
                    # sees a broken image. Logged loudly, because an upstream
                    # that understates Content-Length is the case the running
                    # count exists for and the head check cannot catch.
                    logger.warning(
                        "%s: %s went past %s bytes mid-stream; truncated",
                        policy.name, _safe_host(url), policy.max_bytes,
                    )
                    return
                yield chunk
        finally:
            await stack.aclose()

    # No Content-Length: the limit above can cut the body short, and a length
    # that then does not match is a worse failure than a chunked transfer that
    # simply ends.
    return StreamingResponse(body(), media_type=media_type, headers=_headers(policy))


def image_response(content: bytes, media_type: str, policy: ImagePolicy) -> Response:
    """The buffered twin of `stream_image`'s response, for MWX.

    It exists so that the header set is written in exactly one place even for
    the route that cannot use the streaming path.
    """
    return Response(content, media_type=media_type, headers=_headers(policy))


def public_image_url(path: str) -> str:
    """Turn an absolute path on this API into the URL a reader's browser gets.

    Relative by default, which is right for every deploy that serves images
    from the site the reader is already on, and which removes a whole class of
    bug: a page list cached under one origin cannot be replayed under another,
    and no provider needs to know what this site is called. Producing absolute
    URLs by hand from a setting meant for something else is what
    MwxChapterProvider.image_url used to do.

    IMAGE_PUBLIC_ORIGIN is the escape hatch for moving page images behind a
    separate host or CDN later. It is empty by default and nothing else in the
    codebase needs to know it exists.
    """
    origin = get_settings().IMAGE_PUBLIC_ORIGIN.strip().rstrip("/")
    return f"{origin}{path}" if origin else path


_clients: dict[str, SourceImageClient] = {}


def image_client(
    name: str, *, connections: int, keepalive: int, timeout: float = 30.0
) -> SourceImageClient:
    """One pooled client per route, all closed together at shutdown.

    Registered by name rather than held in each module so that `main.py` has a
    single thing to await in its lifespan; a route that forgets to register
    its own teardown is the reason the Nyora proxy was building a client per
    request in the first place.
    """
    client = _clients.get(name)
    if client is None:
        client = _clients[name] = SourceImageClient(
            connections=connections, keepalive=keepalive, timeout=timeout
        )
    return client


async def close_image_clients() -> None:
    for client in list(_clients.values()):
        await client.aclose()
