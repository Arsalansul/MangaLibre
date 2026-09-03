from __future__ import annotations

from urllib.parse import urljoin

import httpx

from app.services.chapter_providers.base import (
    ChapterBatch,
    ChapterPages,
    ProviderCapabilities,
    SourceChapter,
    SourceTitleCandidate,
)


class NyoraDemonicScansChapterProvider:
    """DemonicScans adapter routed through the isolated Nyora bridge.

    The bridge owns the native parser and proxies ephemeral page images.  This
    service only stores release metadata and source URLs, never image bytes.
    """

    key = "nyora-demonicscans"
    source_id = "parser:DEMONICSCANS"
    capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=False,
        allows_proxying=True,
        supported_languages=frozenset({"en"}),
    )

    def __init__(
        self,
        base_url: str,
        public_url: str,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.public_url = public_url.rstrip("/")
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(timeout=timeout)

    @staticmethod
    def _number(value: object) -> str:
        """Keep Nyora's JSON `1.0` and MangaDex's `1` as one logical chapter."""
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value) if value is not None else "0"

    async def search_titles(self, query: str, *, page: int = 1) -> tuple[SourceTitleCandidate, ...]:
        response = await self.client.get(
            f"{self.base_url}/search",
            params={"source_id": self.source_id, "query": query, "page": page},
        )
        response.raise_for_status()
        return tuple(
            SourceTitleCandidate(
                source_id=str(item["url"]),
                title=str(item["title"]),
                cover_url=item.get("large_cover_url") or item.get("cover_url"),
            )
            for item in response.json().get("entries", [])
            if item.get("url") and item.get("title")
        )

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
        response = await self.client.get(
            f"{self.base_url}/details",
            params={"source_id": self.source_id, "url": source_title_id},
        )
        response.raise_for_status()
        chapters = response.json().get("chapters", [])
        items = tuple(
            SourceChapter(
                # Nyora needs the source chapter URL, so it is deliberately
                # the stable source identifier stored in SourceRelease.
                source_id=str(item["url"]),
                chapter_number=self._number(item.get("number")),
                language="en",
                title=item.get("title") or None,
                volume_number=(self._number(item["volume"]) if item.get("volume") not in (None, 0, "0") else None),
                translator=item.get("scanlator") or None,
                pages_count=1,
                # Unlike MangaPdf, this provider proxies pages itself
                # (allows_proxying=True), so no external_url: setting one would
                # make the reader open demonicscans.org instead of the in-app
                # reader backed by get_pages()/the Nyora bridge image proxy.
            )
            for item in chapters
            if item.get("url")
        )
        return ChapterBatch(items=items[offset:offset + limit], total=len(items))

    async def get_pages(self, source_chapter_id: str) -> ChapterPages:
        response = await self.client.get(
            f"{self.base_url}/pages",
            params={"source_id": self.source_id, "chapter_url": source_chapter_id},
        )
        response.raise_for_status()
        pages = tuple(
            urljoin(f"{self.public_url}/", str(path).lstrip("/"))
            for path in response.json().get("pages", [])
            if isinstance(path, str) and path.startswith("/images/")
        )
        return ChapterPages(source_chapter_id=source_chapter_id, pages=pages)

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()
