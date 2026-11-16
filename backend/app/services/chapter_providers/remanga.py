from __future__ import annotations

import asyncio
import re
import time
from html import unescape
from urllib.parse import urlsplit

import httpx
from jose import jwt

from app.core.config import get_settings
from app.services.chapter_providers.base import (
    CatalogMetadata,
    ChapterBatch,
    ChapterPages,
    FeedEntry,
    ProviderCapabilities,
    SourceChapter,
    SourceLimits,
    SourceTitleCandidate,
    parse_source_datetime,
)
from app.services.chapter_providers.mwx import plain
from app.services.mwx_transport import (
    HostAllowList,
    SourceImageClient,
    fetch_public_async,
    normalize_public_url,
)
from app.vendor.mwx.engine import EmptyCatalogPage, ParserError
from app.services.content_rating import MATURE, SAFE, SUGGESTIVE, from_genres, most_restrictive


API_ORIGIN = "https://api.remanga.org"
API_BASE = f"{API_ORIGIN}/api/v2"
SITE_ORIGIN = "https://remanga.org"
CATALOG_PAGE_SIZE = 30
CATALOG_MAX_PAGE = 1000
CHAPTER_PAGE_SIZE = 50
FEED_PAGE_SIZE = 50
CATALOG_REQUEST_DELAY_SECONDS = 0.75


def _title_url(slug: str) -> str:
    return f"{SITE_ORIGIN}/manga/{slug.strip('/')}"


def _slug(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("ReManga title id is empty")
    if "://" not in value:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise ValueError("Invalid ReManga title id")
        return value
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or parts.hostname != "remanga.org":
        raise ValueError("Invalid ReManga title URL")
    match = re.fullmatch(r"/manga/([^/]+)/?", parts.path)
    if not match:
        raise ValueError("Invalid ReManga title URL")
    return match.group(1)


def _chapter_id(value: str) -> int:
    match = re.search(r"(?:^|/)([0-9]+)/?$", value.strip())
    if not match:
        raise ValueError("Invalid ReManga chapter id")
    return int(match.group(1))


def _cover_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.startswith(("https://", "http://")):
        return value.replace("http://", "https://", 1)
    path = value.lstrip("/")
    if not path.startswith("media/"):
        path = f"media/{path}"
    return f"{API_ORIGIN}/{path}"


def _best_cover(data: dict) -> str | None:
    cover = data.get("cover") or data.get("img") or {}
    if not isinstance(cover, dict):
        return None
    return _cover_url(cover.get("high") or cover.get("mid") or cover.get("low"))


def _rows(payload: dict) -> list[dict]:
    """Return list results from both the retired v1 and current v2 shapes."""
    rows = payload.get("results")
    if rows is None:
        rows = payload.get("content")
    return rows if isinstance(rows, list) else []


def _object(payload: dict) -> dict:
    """Return an object response from both the retired v1 and current v2 shapes."""
    content = payload.get("content")
    return content if isinstance(content, dict) else payload


def _status(data: dict) -> str | None:
    value = data.get("translate_status") or data.get("status")
    if isinstance(value, dict):
        value = value.get("name")
    normalized = str(value or "").casefold()
    if any(token in normalized for token in ("заверш", "окончен", "complete")):
        return "completed"
    if any(token in normalized for token in ("продолжа", "выходит", "ongoing")):
        return "ongoing"
    if any(token in normalized for token in ("заморож", "приостанов", "hiatus")):
        return "hiatus"
    if any(token in normalized for token in ("отмен", "cancel")):
        return "cancelled"
    return None


def _type(data: dict) -> str | None:
    value = data.get("type")
    if isinstance(value, dict):
        value = value.get("name")
    normalized = str(value or "").casefold()
    if "манхва" in normalized or "manhwa" in normalized:
        return "manhwa"
    if "маньхуа" in normalized or "manhua" in normalized:
        return "manhua"
    if normalized:
        return "manga"
    return None


def _names(data: dict) -> list[str]:
    values = [data.get("main_name"), data.get("secondary_name")]
    another = data.get("another_name")
    if isinstance(another, str):
        values.extend(re.split(r"\s*(?:/|;|\n)\s*", another))
    return list(dict.fromkeys(
        plain(unescape(value)).strip()
        for value in values
        if isinstance(value, str) and plain(unescape(value)).strip()
    ))


class ReMangaChapterProvider:
    parser = "remanga"
    key = "mwx-remanga"
    name = "ReManga"
    language = "ru"
    may_create_titles = True
    supports_title_search = True
    html_hosts = frozenset({"api.remanga.org", "remanga.org"})
    # ReManga currently serves chapter pages from both CDN generations.
    # Keep this explicit: accepting every subdomain of reimg.org would weaken
    # the SSRF boundary used by the image proxy.
    image_hosts = HostAllowList.from_spec(
        ["img.reimg.org", "img.reimg2.org", "reimg.org", "reimg2.org"],
        [
            {"prefix": "img", "domain": "reimg.org"},
            {"prefix": "img", "domain": "reimg2.org"},
        ],
    )
    cover_hosts = HostAllowList.from_spec(["api.remanga.org", "remanga.org"])
    capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=False,
        allows_proxying=True,
        supported_languages=frozenset({"ru"}),
        chapter_page_size=None,
    )

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        settings = get_settings()
        self.limits = SourceLimits.create(
            html=settings.MWX_SOURCE_HTML_CONCURRENCY,
            image=settings.MWX_SOURCE_IMAGE_CONCURRENCY,
        )
        self.client = client or httpx.AsyncClient(
            base_url=API_BASE,
            timeout=30,
            follow_redirects=False,
            headers={"Accept": "application/json", "User-Agent": "MangaLibre/1.0"},
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        )
        self._owns_client = client is None
        self._catalog_total_pages: int | None = None
        self.image_client = SourceImageClient(
            connections=settings.MWX_SOURCE_IMAGE_CONCURRENCY + 4,
            keepalive=settings.MWX_SOURCE_IMAGE_CONCURRENCY,
        )

    async def _get(self, path: str, *, params: dict | None = None) -> dict:
        async with self.limits.html_slots:
            response = await self.client.get(path, params=params)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ParserError("ReManga returned a non-object response")
        return payload

    async def search_titles(self, query: str, *, page: int = 1):
        payload = await self._get("/search/", params={
            "query": query, "count": 20, "page": page, "field": "titles",
        })
        return tuple(
            SourceTitleCandidate(
                source_id=_title_url(item["dir"]),
                title=plain(unescape(item.get("main_name") or item.get("secondary_name") or "")),
                cover_url=_best_cover(item),
            )
            for item in _rows(payload)
            if item.get("dir") and (item.get("main_name") or item.get("secondary_name"))
        )

    async def get_catalog(self, *, max_pages: int, start_page: int = 1) -> list[dict]:
        entries: list[dict] = []
        for virtual_page in range(start_page, start_page + max_pages):
            ordering = "id"
            page = virtual_page
            if virtual_page > CATALOG_MAX_PAGE:
                if self._catalog_total_pages is None:
                    head = await self._get("/search/catalog/", params={
                        "page": 1, "count": CATALOG_PAGE_SIZE,
                        "ordering": "id", "content": "manga",
                    })
                    self._catalog_total_pages = int(
                        (head.get("meta") or head.get("props") or {}).get("total_pages") or 0
                    )
                if virtual_page > self._catalog_total_pages:
                    raise EmptyCatalogPage(
                        f"remanga: catalogue page {virtual_page} is past EOF"
                    )
                ordering = "-id"
                page = self._catalog_total_pages - virtual_page + 1
            payload = await self._get("/search/catalog/", params={
                "page": page,
                "count": CATALOG_PAGE_SIZE,
                "ordering": ordering,
                "content": "manga",
            })
            props = payload.get("meta") or payload.get("props") or {}
            if props.get("total_pages"):
                self._catalog_total_pages = int(props["total_pages"])
            rows = _rows(payload)
            if not rows:
                raise EmptyCatalogPage(
                    f"remanga: catalogue page {virtual_page} is empty"
                )
            entries.extend({
                "link": _title_url(item["dir"]),
                "title": plain(unescape(item.get("main_name") or item.get("secondary_name") or "")),
                "cover": _best_cover(item) or "",
            } for item in rows if item.get("dir"))
            if virtual_page == self._catalog_total_pages:
                break
            await asyncio.sleep(CATALOG_REQUEST_DELAY_SECONDS)
        return entries

    async def _detail(self, source_title_id: str) -> dict:
        payload = await self._get(f"/titles/{_slug(source_title_id)}/")
        data = _object(payload)
        if not isinstance(data, dict) or not data.get("dir"):
            raise LookupError(f"ReManga title is unavailable: {source_title_id}")
        return data

    @staticmethod
    def _snapshot(data: dict) -> dict:
        names = _names(data)
        if not names:
            raise ParserError("ReManga title has no name")
        localized = {"ru": names[0]}
        if len(names) > 1:
            localized["en"] = names[1]
        creator_groups = data.get("creators") or []
        if isinstance(creator_groups, dict):
            creator_rows = [row for rows in creator_groups.values() if isinstance(rows, list) for row in rows]
        elif isinstance(creator_groups, list):
            # v2 returns publishers beside authors and artists. Type 3 is the
            # publisher role and does not belong in the catalogue's authors.
            creator_rows = [
                row for row in creator_groups
                if isinstance(row, dict) and row.get("type") != 3
            ]
        else:
            creator_rows = []
        creators = [
            plain(row.get("name", "")) for row in creator_rows
            if isinstance(row, dict) and plain(row.get("name", ""))
        ]
        genres = [
            plain(row.get("name", "")) for row in data.get("genres") or []
            if isinstance(row, dict) and plain(row.get("name", ""))
        ]
        age_limit = data.get("age_limit") or 0
        if isinstance(age_limit, dict):
            age_limit = age_limit.get("id") or 0
        source_rating = (
            SUGGESTIVE if data.get("is_erotic")
            else MATURE if int(age_limit) >= 18
            else SAFE
        )
        content_rating = most_restrictive(source_rating, from_genres(genres))
        return {
            "title": names[0],
            "language": "ru",
            "localized_title": names[0],
            "alt_titles": names,
            "description": plain(data.get("description") or "") or None,
            "cover_image": _best_cover(data),
            "status": _status(data),
            "content_rating": content_rating,
            "is_adult": content_rating in {"suggestive", "explicit"},
            "genres": list(dict.fromkeys(genres)),
            "authors": list(dict.fromkeys(creators)),
            "external_title_id": None,
            "localized_titles": localized,
            "languages": ["ru"],
            "type": _type(data),
            "year": data.get("issue_year"),
            "chapter_count_hint": data.get("count_chapters"),
            "credits": [],
        }

    async def catalog_metadata(
        self, source_title_id: str, *, fallback_title: str | None = None,
    ) -> CatalogMetadata:
        data = await self._detail(source_title_id)
        return CatalogMetadata(
            source_title_id=_title_url(data["dir"]),
            snapshot=self._snapshot(data),
            raw=data,
        )

    async def get_metadata(self, source_title_id: str, *, include_chapters: bool = True) -> dict:
        data = await self._detail(source_title_id)
        snapshot = self._snapshot(data)
        return {
            "source": self.parser,
            "link": _title_url(data["dir"]),
            "title": snapshot["title"],
            "summary": snapshot["description"] or "",
            "cover": snapshot["cover_image"] or "",
            "status": snapshot["status"],
            "is_mature": snapshot["is_adult"],
            "genres": snapshot["genres"],
            "author": snapshot["authors"],
            "chapters": [],
        }

    @staticmethod
    def _main_branch(data: dict) -> dict | None:
        branches = [branch for branch in data.get("branches") or [] if branch.get("id")]
        return max(
            branches,
            key=lambda branch: (int(branch.get("count_chapters") or 0),
                                int(branch.get("total_votes") or 0)),
            default=None,
        )

    async def _branch_chapters(self, branch: dict) -> list[dict]:
        total = int(branch.get("count_chapters") or 0)
        rows: list[dict] = []
        page = 1
        while page == 1 or len(rows) < total:
            payload = await self._get("/titles/chapters/", params={
                "branch_id": branch["id"], "ordering": "-index",
                "page": page, "count": CHAPTER_PAGE_SIZE,
            })
            batch = _rows(payload)
            if not batch:
                break
            rows.extend(batch)
            if len(batch) < CHAPTER_PAGE_SIZE:
                break
            page += 1
        return rows

    async def get_chapters(
        self, source_title_id: str, *, languages: frozenset[str],
        limit: int = 100, offset: int = 0,
    ) -> ChapterBatch:
        if languages and "ru" not in languages:
            return ChapterBatch((), 0)
        data = await self._detail(source_title_id)
        branch = self._main_branch(data)
        if branch is None:
            return ChapterBatch((), 0)
        publisher = ", ".join(
            plain(row.get("name", "")) for row in branch.get("publishers") or []
            if isinstance(row, dict) and plain(row.get("name", ""))
        ) or None
        items = []
        for row in await self._branch_chapters(branch):
            if row.get("is_paid") and not row.get("is_bought"):
                continue
            chapter = str(row.get("chapter") or "").strip()
            chapter_id = row.get("id")
            if not chapter or not chapter_id:
                continue
            items.append(SourceChapter(
                source_id=f"{_title_url(data['dir'])}/chapter/{chapter_id}",
                chapter_number=chapter,
                volume_number=str(row.get("tome")) if row.get("tome") is not None else None,
                language="ru",
                title=plain(row.get("name") or "") or None,
                translator=publisher,
                pages_count=1,
                published_at=parse_source_datetime(row.get("pub_date") or row.get("upload_date")),
            ))
        return ChapterBatch(tuple(items[offset:offset + limit]), len(items))

    async def latest_releases(self, *, page: int = 1) -> tuple[FeedEntry, ...]:
        payload = await self._get("/titles/last-chapters/", params={
            "page": page, "count": FEED_PAGE_SIZE,
        })
        entries = []
        for row in _rows(payload):
            work = row.get("title") if isinstance(row.get("title"), dict) else row
            slug = work.get("dir")
            chapter_id = row.get("chapter_id") or row.get("id")
            title = plain(unescape(work.get("main_name") or work.get("secondary_name") or ""))
            chapter = str(row.get("chapter") or "").strip()
            if not slug or not title or not chapter_id:
                continue
            candidate = SourceTitleCandidate(
                source_id=_title_url(slug), title=title, cover_url=_best_cover(work),
            )
            releases = () if not chapter else (SourceChapter(
                source_id=f"{_title_url(slug)}/chapter/{chapter_id}",
                chapter_number=chapter,
                volume_number=str(row.get("tome")) if row.get("tome") is not None else None,
                language="ru",
                title=plain(row.get("name") or "") or None,
                pages_count=1,
            ),)
            entries.append(FeedEntry(candidate=candidate, chapters=releases))
        return tuple(entries)

    def image_url(self, url: str, chapter_url: str) -> str:
        url = normalize_public_url(url, self.image_hosts)
        settings = get_settings()
        token = jwt.encode({
            "url": url,
            "chapter": chapter_url,
            "source": self.key,
            "aud": "mwx-image",
            "exp": int(time.time()) + 3600,
        }, settings.SECRET_KEY, algorithm="HS256")
        parts = urlsplit(settings.NYORA_IMAGE_PUBLIC_URL)
        origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""
        return f"{origin}/api/mwx/images/{token}"

    async def get_pages(self, source_chapter_id: str) -> ChapterPages:
        payload = await self._get(f"/titles/chapters/{_chapter_id(source_chapter_id)}/")
        data = _object(payload)
        pages = []
        for group in data.get("pages") or []:
            for row in group if isinstance(group, list) else [group]:
                if isinstance(row, dict) and row.get("link"):
                    pages.append(self.image_url(row["link"], source_chapter_id))
        if not pages:
            raise ParserError("ReManga chapter has no accessible pages")
        return ChapterPages(source_chapter_id, tuple(pages))

    async def fetch_image(self, url: str, chapter_url: str):
        _chapter_id(chapter_url)
        return await fetch_public_async(
            self.image_client.get(), url, hosts=self.image_hosts,
            headers={"User-Agent": "MangaLibre/1.0", "Referer": f"{SITE_ORIGIN}/"},
            image=True,
        )

    async def fetch_cover(self, url: str, title_url: str):
        _slug(title_url)
        return await fetch_public_async(
            self.image_client.get(), url, hosts=self.cover_hosts,
            headers={"User-Agent": "MangaLibre/1.0", "Referer": f"{SITE_ORIGIN}/"},
            image=True,
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()
        await self.image_client.aclose()
