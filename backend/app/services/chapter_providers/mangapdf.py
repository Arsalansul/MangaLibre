from __future__ import annotations

import httpx

from app.services.chapter_providers.base import (
    ChapterBatch,
    ChapterPages,
    ProviderCapabilities,
    SourceChapter,
    SourceTitleCandidate,
    parse_source_datetime,
)


class MangaPdfChapterProvider:
    """Adapter for MangaPDF's documented public read-only API."""

    key = "mangapdf"
    name = "MangaPDF"
    capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=True,
        allows_proxying=False,
        supported_languages=frozenset({"en"}),
        # One manga endpoint carries every chapter; there is nothing to page.
        chapter_page_size=None,
    )

    def __init__(self, base_url: str, timeout: float = 20.0, client: httpx.AsyncClient | None = None):
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(
            timeout=timeout,
        )
        self.client.headers.update({"X-Client": "api-consumer", "Accept": "application/json"})

    @staticmethod
    def _candidates(payload: dict) -> tuple[SourceTitleCandidate, ...]:
        """Both listing endpoints answer with the same item shape."""
        return tuple(
            SourceTitleCandidate(
                source_id=str(item["id"]),
                title=str(item["title"]),
                cover_url=item.get("thumbnail_url"),
            )
            for item in payload.get("items", [])
            if item.get("id") and item.get("title")
        )

    async def search_titles(self, query: str, *, page: int = 1) -> tuple[SourceTitleCandidate, ...]:
        response = await self.client.get(
            f"{self.base_url}/api/v1/mihon/search",
            params={"q": query, "page": page},
        )
        response.raise_for_status()
        return self._candidates(response.json())

    async def list_catalog(self) -> tuple[SourceTitleCandidate, ...]:
        """Return MangaPDF's public catalog without per-title search calls."""
        page = 1
        catalog: list[SourceTitleCandidate] = []
        while True:
            response = await self.client.get(
                f"{self.base_url}/api/v1/mihon/popular",
                params={"page": page},
            )
            response.raise_for_status()
            payload = response.json()
            catalog.extend(self._candidates(payload))
            if not payload.get("has_next"):
                return tuple(catalog)
            page += 1

    async def get_chapters(
        self,
        source_title_id: str,
        *,
        languages: frozenset[str],
        limit: int = 100,
        offset: int = 0,
    ) -> ChapterBatch:
        if languages and "en" not in languages:
            return ChapterBatch((), 0)
        response = await self.client.get(f"{self.base_url}/api/v1/mihon/manga/{source_title_id}")
        response.raise_for_status()
        raw = response.json().get("chapters", [])
        chapters = tuple(
            SourceChapter(
                source_id=str(item["id"]),
                chapter_number=str(item["number"] if item.get("number") is not None else "0"),
                language="en",
                title=item.get("name") or None,
                translator=item.get("scanlator") or None,
                # A non-zero sentinel preserves the release; exact page count
                # is available only from the separate pages endpoint.
                pages_count=1,
                published_at=parse_source_datetime(item.get("uploaded_at")),
            )
            for item in raw
            if item.get("id")
        )
        return ChapterBatch(chapters[offset:offset + limit], len(chapters))

    async def get_pages(self, source_chapter_id: str) -> ChapterPages:
        response = await self.client.get(
            f"{self.base_url}/api/v1/mihon/chapter/{source_chapter_id}/pages"
        )
        response.raise_for_status()
        pages = sorted(response.json().get("pages", []), key=lambda item: item.get("index", 0))
        return ChapterPages(
            source_chapter_id,
            tuple(str(item["image_url"]) for item in pages if item.get("image_url")),
        )

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()
