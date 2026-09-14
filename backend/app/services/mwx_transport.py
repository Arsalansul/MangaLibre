"""Bounded public-source transport shared by MWX probes and providers."""
from __future__ import annotations

import ipaddress
import socket
from io import BytesIO
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
# Imported for the side effect of registering AVIF with Pillow, which has no
# decoder for it before 11.3. Without this every .avif cover -- mangakatana
# serves nothing else -- reaches verify() below and leaves as a 502.
import pillow_avif  # noqa: F401
from PIL import Image

IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
SAFE_HEADERS = {"accept", "accept-language", "user-agent", "referer", "site-id", "content-type"}


def normalize_public_url(url: str, hosts: frozenset[str] | None) -> str:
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


def check_public_dns(url: str) -> None:
    host = urlsplit(url).hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
        raise ValueError("Source resolved to a non-public address")


def source_headers(config: dict, section: dict | None = None, *, referer: str | None = None) -> dict:
    headers = {"user-agent": "MangaWatcherX", "referer": config["host"], "accept": "*/*"}
    for key, value in (section or {}).get("headers", {}).items():
        if key.lower() in SAFE_HEADERS and isinstance(value, str) and "%%" not in value:
            headers[key.lower()] = value
    if referer:
        headers["referer"] = referer
    return headers


def fetch_public(client: httpx.Client, url: str, *, hosts: frozenset[str] | None,
                 headers: dict, image: bool = False, visited: set[str] | None = None):
    limit = MAX_IMAGE_BYTES if image else 5 * 1024 * 1024
    for _ in range(5):
        url = normalize_public_url(url, hosts)
        check_public_dns(url)
        if visited is not None:
            visited.add(urlsplit(url).hostname)
        with client.stream("GET", url, headers=headers) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            media_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
            if image and media_type not in IMAGE_TYPES | {"application/octet-stream"}:
                raise ValueError(f"Source returned {media_type}, not an image")
            if int(response.headers.get("content-length", "0")) > limit:
                raise ValueError("Source response exceeds size limit")
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > limit:
                    raise ValueError("Source response exceeds size limit")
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
    raise ValueError("Too many source redirects")
