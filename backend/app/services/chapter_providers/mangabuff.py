"""Mangabuff's bundled MWX parser, with a bounded, source-only transport."""
from __future__ import annotations

import asyncio
import html
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from jose import jwt

from app.core.config import get_settings
from app.services.chapter_providers.base import ChapterBatch, ChapterPages, ProviderCapabilities, SourceChapter
from app.vendor.mwx.engine import Engine, ParserError, load_source

SOURCE_DIR = Path(__file__).resolve().parents[2] / "vendor" / "mwx"
HEADERS = {"User-Agent": "MangaWatcherX", "Referer": "https://mangabuff.ru/"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
_CHAPTER = re.compile(r"^/manga/[^/]+/([0-9]+(?:\.[0-9]+)?)/([0-9]+(?:\.[0-9]+)?)/?$")


def validate_url(url: str, *, image: bool = False) -> str:
    parts = urlsplit(url)
    host = parts.hostname or ""
    allowed = host == "mangabuff.ru" or (image and re.fullmatch(r"c[0-9]+\.mangabuff\.ru", host))
    if (parts.scheme != "https" or not allowed or parts.port not in (None, 443)
            or parts.username or parts.password or parts.fragment or "\\" in url):
        raise ValueError("URL is outside the Mangabuff source")
    return url


class MangabuffEngine(Engine):
    def fetch(self, url, section=None):
        validate_url(url)
        # No automatic redirects: a source response must not send this server
        # to arbitrary hosts. Parser-provided authentication is never used.
        with httpx.Client(timeout=30, follow_redirects=False, headers=HEADERS) as client:
            with client.stream("GET", url) as response:
                response.raise_for_status()
                data = bytearray()
                for chunk in response.iter_bytes():
                    data.extend(chunk)
                    if len(data) > 5 * 1024 * 1024:
                        raise ParserError("Mangabuff HTML exceeds 5 MiB")
                text = data.decode("utf-8", errors="replace")
                if re.fullmatch(r"/manga/[^/]+/?", urlsplit(url).path):
                    self.title_html = text
                return text, str(response.url)

    def manga(self, url):
        result = super().manga(url)
        text = getattr(self, "title_html", "")
        alt = re.search(r'<h3 class="manga__name-alt">(.*?)</h3>', text, re.S)
        result["alt_titles"] = [html.unescape(name).strip() for name in
                                re.findall(r"<span>(.*?)</span>", alt.group(1) if alt else "", re.S)]
        result["genres"] = list(dict.fromkeys(html.unescape(name).strip() for name in
            re.findall(r'<a href="https://mangabuff.ru/genres/[^\"]+" class="tags__item">([^<]+)</a>', text)))
        return result


def make_engine():
    return MangabuffEngine(load_source("mangabuff", SOURCE_DIR), allow_sensitive_headers=False)


def image_token(url: str) -> str:
    validate_url(url, image=True)
    return jwt.encode({"url": url, "aud": "mangabuff-image", "exp": int(time.time()) + 3600},
                      get_settings().SECRET_KEY, algorithm="HS256")


def image_url(url: str) -> str:
    # Derive the API origin, not the optional uploaded-media/CDN origin.
    parts = urlsplit(get_settings().NYORA_IMAGE_PUBLIC_URL)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""
    return f"{origin}/api/mangabuff/images/{image_token(url)}"


class MangabuffChapterProvider:
    key = "mangabuff"
    name = "MangaBuff"
    capabilities = ProviderCapabilities(
        provides_pages=True, allows_embedding=False, allows_proxying=True,
        supported_languages=frozenset({"ru"}), chapter_page_size=None,
    )

    async def get_metadata(self, url: str) -> dict:
        validate_url(url)
        if not re.fullmatch(r"/manga/[^/]+/?", urlsplit(url).path):
            raise ValueError("Expected a Mangabuff title URL")
        return await asyncio.to_thread(make_engine().manga, url)

    @staticmethod
    def chapters_from_metadata(metadata: dict) -> tuple[SourceChapter, ...]:
        items = {}
        for chapter in metadata["chapters"]:
            url = validate_url(chapter["link"])
            match = _CHAPTER.fullmatch(urlsplit(url).path)
            if not match:
                # Never substitute list positions for real chapter numbers.
                raise ParserError(f"Unsupported Mangabuff chapter URL: {url}")
            volume, number = match.groups()
            number = number.rstrip("0").rstrip(".") if "." in number else number
            items[url] = SourceChapter(
                source_id=url, chapter_number=number, volume_number=volume,
                language="ru", title=" ".join(chapter.get("title", "").split()), pages_count=1,
            )
        return tuple(items.values())

    async def get_chapters(self, source_title_id: str, *, languages: frozenset[str], limit=100, offset=0):
        if languages and "ru" not in languages:
            return ChapterBatch((), 0)
        items = self.chapters_from_metadata(await self.get_metadata(source_title_id))
        return ChapterBatch(items[offset:offset + limit], len(items))

    async def get_pages(self, source_chapter_id: str):
        validate_url(source_chapter_id)
        if not _CHAPTER.fullmatch(urlsplit(source_chapter_id).path):
            raise ValueError("Expected a Mangabuff chapter URL")
        pages = await asyncio.to_thread(make_engine().chapter, source_chapter_id)
        return ChapterPages(source_chapter_id, tuple(image_url(url) for url in pages))

    async def close(self):
        pass
