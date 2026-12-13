"""Bounded public-source transport shared by MWX probes and providers."""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
# Imported for the side effect of registering AVIF with Pillow, which has no
# decoder for it before 11.3. Without this every .avif cover -- mangakatana
# serves nothing else -- reaches verify() below and leaves as a 502.
import pillow_avif  # noqa: F401
from PIL import Image

from app.services.source_failures import BlockedSourceRedirect, SourceDeadlineExceeded

IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
SAFE_HEADERS = {"accept", "accept-language", "user-agent", "referer", "site-id", "content-type"}


@dataclass(frozen=True, slots=True)
class HostAllowList:
    """Exact hosts, plus numbered subdomains for sources that shard their CDN.

    The manifest supplies data, never pattern syntax: a shard is
    ``{"prefix": "c", "domain": "mangabuff.ru"}``, and the dot boundary, the
    anchoring and the digits-only label are decided here. A glob or regex in
    the manifest would put those decisions in a file nobody type-checks, where
    one missing character turns `*.mangabuff.ru` into `*mangabuff.ru` -- which
    admits `evilmangabuff.ru`, a domain an attacker can register today.
    """

    exact: frozenset[str]
    shards: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_spec(cls, hosts, shards=()) -> "HostAllowList":
        """Built at import time by build_mwx_providers, so a bad manifest
        stops the process instead of quietly widening one source."""
        exact = frozenset(hosts)
        rules = []
        for shard in shards:
            prefix, domain = shard.get("prefix", ""), shard.get("domain", "")
            if (not re.fullmatch(r"[a-z]*", prefix)
                    or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", domain)
                    or domain not in exact):
                raise ValueError(f"Invalid image host shard: {shard!r}")
            rules.append((prefix, domain))
        return cls(exact, tuple(rules))

    def __contains__(self, host: object) -> bool:
        if host in self.exact:
            return True
        label, dot, parent = str(host).partition(".")
        for prefix, domain in self.shards:
            if not dot or parent != domain or not label.startswith(prefix):
                continue
            digits = label[len(prefix):]
            # Explicit ASCII range, not str.isdigit(): that accepts Unicode
            # digits, so a host spelled with Arabic-Indic digits would pass.
            # Requiring
            # ASCII digits here is also what keeps the shard a single extra label --
            # c3.evil.mangabuff.ru fails on the parent, c3x on the digits.
            if digits and all("0" <= character <= "9" for character in digits):
                return True
        return False


def normalize_public_url(url: str, hosts: frozenset[str] | HostAllowList | None) -> str:
    if not isinstance(url, str) or len(url) > 4096 or any(ord(c) < 32 for c in url) or "\\" in url:
        raise ValueError("Invalid source URL")
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username
            or parts.password or parts.port not in (None, 80, 443)):
        raise ValueError("Invalid source URL")
    host = parts.hostname.lower()
    if hosts is not None and host not in hosts:
        raise ValueError(f"Source host is not enabled: {host}")
    # Legacy configurations contain HTTP URLs. Transport always uses TLS.
    return urlunsplit(("https", host, parts.path or "/", parts.query, ""))


def redirect_target(url: str, response: httpx.Response,
                    hosts: frozenset[str] | HostAllowList | None) -> str:
    target = urljoin(url, response.headers["location"])
    # Validate the URL before reporting an unlisted hostname. Temporary
    # redirects often lead to sign-in pages and aren't evidence of a move.
    if hosts is not None and response.status_code in (301, 308):
        host = urlsplit(normalize_public_url(target, None)).hostname
        if host not in hosts and host and len(host) <= 253 and re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?",
            host,
        ):
            raise BlockedSourceRedirect(urlsplit(url).hostname, host, response.status_code)
    return target


def _reject_private_addresses(addresses) -> None:
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise ValueError("Source resolved to a non-public address")


def check_public_dns(url: str) -> None:
    host = urlsplit(url).hostname
    _reject_private_addresses(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM))


async def check_public_dns_async(url: str) -> None:
    """The same guard without stalling the loop.

    socket.getaddrinfo blocks, and the async path runs one per redirect hop and
    about twenty per chapter; a sick resolver would freeze every other request
    in the process, not just this one.
    """
    host = urlsplit(url).hostname
    loop = asyncio.get_running_loop()
    _reject_private_addresses(await loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM))


def source_headers(config: dict, section: dict | None = None, *, referer: str | None = None) -> dict:
    headers = {"user-agent": "MangaWatcherX", "referer": config["host"], "accept": "*/*"}
    for key, value in (section or {}).get("headers", {}).items():
        if key.lower() in SAFE_HEADERS and isinstance(value, str) and "%%" not in value:
            headers[key.lower()] = value
    if referer:
        headers["referer"] = referer
    return headers


def _accepted_media_type(response, *, image: bool, limit: int) -> str:
    """Everything decided from the response head, before a byte is downloaded."""
    response.raise_for_status()
    media_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
    if image and media_type not in IMAGE_TYPES | {"application/octet-stream"}:
        raise ValueError(f"Source returned {media_type}, not an image")
    if int(response.headers.get("content-length", "0")) > limit:
        raise ValueError("Source response exceeds size limit")
    return media_type


def _validated_body(data: bytearray, url: str, media_type: str, *, image: bool):
    """The served Content-Type comes from the decoder, never from the source.

    Image.MIME is read before verify() because verify() invalidates the object,
    and the order is the whole point: a source that labels a document as
    image/png cannot make this server hand it to a browser as one.
    """
    if not data:
        raise ValueError("Source returned an empty response")
    if image:
        with Image.open(BytesIO(data)) as parsed:
            actual_type = Image.MIME.get(parsed.format)
            parsed.verify()
        if actual_type not in IMAGE_TYPES:
            raise ValueError("Unsupported source image format")
        media_type = actual_type
    return bytes(data), url, media_type


def fetch_public(client: httpx.Client, url: str, *, hosts: frozenset[str] | HostAllowList | None,
                 headers: dict, image: bool = False, visited: set[str] | None = None,
                 deadline: float | None = None):
    """`deadline` is a `time.monotonic()` stamp; None means unbounded, as before.

    Only the blocking twin takes one. This is the call that runs on a worker
    thread holding a source's html slot, and a caller checking its budget
    between fetches still waits out whatever this call has already started:
    five redirect hops, each with its own connect and read timeout. The image
    path below has no walk and no thread to bound, so it keeps the shape it
    had -- the one place the two deliberately differ, and it touches none of
    the host, redirect, size or format decisions that the shared helpers make.
    """
    limit = MAX_IMAGE_BYTES if image else 5 * 1024 * 1024
    for _ in range(5):
        timeout = httpx.USE_CLIENT_DEFAULT
        if deadline is not None:
            # Per hop, not once per call: five hops sharing one reading of the
            # clock would be five times the budget. This bounds each phase of
            # a hop, not their sum -- HTTPTransport(retries=2) re-attempts a
            # failed connection, and the resolver call below has no timeout at
            # any layer -- so it shortens the tail rather than removing it.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SourceDeadlineExceeded("source walk ran out of time")
            timeout = httpx.Timeout(remaining)
        url = normalize_public_url(url, hosts)
        check_public_dns(url)
        if visited is not None:
            visited.add(urlsplit(url).hostname)
        with client.stream("GET", url, headers=headers, timeout=timeout) as response:
            if response.is_redirect:
                url = redirect_target(url, response, hosts)
                continue
            media_type = _accepted_media_type(response, image=image, limit=limit)
            # Streamed rather than read whole: Content-Length is only the fast
            # path, and a source that omits or understates it is exactly the
            # one this limit exists for.
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError("Source response exceeds size limit")
        return _validated_body(data, url, media_type, image=image)
    raise ValueError("Too many source redirects")


async def fetch_public_async(client: httpx.AsyncClient, url: str, *,
                             hosts: frozenset[str] | HostAllowList | None,
                             headers: dict, image: bool = False, visited: set[str] | None = None):
    """The image path's twin of fetch_public, over a pooled client.

    Deliberately the same shape line for line. Only the client plumbing
    differs: every decision about hosts, redirects, size and format lives in
    the helpers both call, because that is the part where drift becomes a hole.
    """
    limit = MAX_IMAGE_BYTES if image else 5 * 1024 * 1024
    for _ in range(5):
        url = normalize_public_url(url, hosts)
        await check_public_dns_async(url)
        if visited is not None:
            visited.add(urlsplit(url).hostname)
        # async with, not send(stream=True): the redirect `continue` below has
        # to release the connection, and on a pooled client a missed release is
        # permanent -- capacity would decay one redirect at a time.
        async with client.stream("GET", url, headers=headers) as response:
            if response.is_redirect:
                url = redirect_target(url, response, hosts)
                continue
            media_type = _accepted_media_type(response, image=image, limit=limit)
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError("Source response exceeds size limit")
        if image:
            # Pillow decodes the whole image. That is real CPU, about twenty
            # times per chapter, and on the loop it would stall every other
            # request in the process.
            return await asyncio.to_thread(_validated_body, data, url, media_type, image=True)
        return _validated_body(data, url, media_type, image=False)
    raise ValueError("Too many source redirects")


class SourceImageClient:
    """One pooled AsyncClient per source, rebuilt when the event loop changes.

    A client per request cost a TCP and TLS handshake for every page of every
    chapter. Pooling them is only safe lazily, though: providers are
    module-level singletons, so a client created under one test's event loop
    would otherwise be reused -- and hang -- under the next one.
    """

    def __init__(self, *, connections: int, keepalive: int, timeout: float = 30.0):
        self._connections = connections
        self._keepalive = keepalive
        self._timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def get(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or self._loop is not loop:
            self._client = httpx.AsyncClient(
                # No pool timeout: the semaphores above this already bound how
                # many requests can exist, and a PoolTimeout would be
                # classified as a retryable CDN failure and answered with more
                # load -- a queue signal turned into a retry storm.
                timeout=httpx.Timeout(self._timeout, connect=self._timeout, pool=None),
                follow_redirects=False,
                limits=httpx.Limits(
                    max_connections=self._connections,
                    max_keepalive_connections=self._keepalive,
                    # Drop idle sockets before a CDN does. Its close arrives as
                    # a failure on the next request, which a client built per
                    # request never had to see.
                    keepalive_expiry=15.0,
                ),
                # No transport retries: app/api/mwx.py already retries once,
                # and stacking the two multiplies the worst case instead of
                # adding to it.
                #
                # A shared client also shares a cookie jar, so a CDN's bot
                # filter can pin one session across every reader. Accepted
                # knowingly: these requests carry no identity worth keeping
                # apart, and clearing the jar per request would undo the
                # pooling this class exists for.
            )
            self._loop = loop
        return self._client

    async def aclose(self) -> None:
        client, self._client, self._loop = self._client, None, None
        if client is not None and not client.is_closed:
            await client.aclose()
