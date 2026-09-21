from __future__ import annotations

from app.services.chapter_providers.base import (
    CatalogMetadata,
    ChapterBatch,
    ChapterPages,
    ProviderCapabilities,
    SourceChapter,
)
from app.services.mangadex_service import MangaDexService, mangadex_service


class MangaDexChapterProvider:
    key = "mangadex"
    name = "MangaDex"
    capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=True,
        allows_proxying=False,
        supported_languages=frozenset({"ru", "en", "ja", "ko", "zh"}),
    )

    # The richest description any source gives us, and the one whose own id
    # `titles.mangadex_id` is: a row created from it is indistinguishable from
    # one `sync_manga` imported, which is where most of the catalogue came from.
    may_create_titles = True

    def __init__(self, client: MangaDexService | None = None):
        self.client = client or mangadex_service

    async def get_chapters(
        self,
        source_title_id: str,
        *,
        languages: frozenset[str],
        limit: int = 100,
        offset: int = 0,
    ) -> ChapterBatch:
        payload = await self.client.get_chapters(
            source_title_id,
            translated_language=sorted(languages),
            order={"chapter": "asc"},
            limit=limit,
            offset=offset,
        )
        items = tuple(self._chapter(item) for item in payload.get("data", []))
        return ChapterBatch(items=items, total=int(payload.get("total", len(items))))

    @staticmethod
    def _chapter(item: dict) -> SourceChapter:
        attributes = item.get("attributes", {})
        translator = next(
            (
                relation.get("attributes", {}).get("name")
                for relation in item.get("relationships", [])
                if relation.get("type") == "scanlation_group"
            ),
            None,
        )
        return SourceChapter(
            source_id=item.get("id", ""),
            chapter_number=attributes.get("chapter") or "0",
            language=attributes.get("translatedLanguage") or "ru",
            title=attributes.get("title") or None,
            volume_number=attributes.get("volume"),
            translator=translator,
            pages_count=int(attributes.get("pages") or 0),
            content_hash=attributes.get("hash"),
            external_url=attributes.get("externalUrl"),
        )

    async def catalog_metadata(self, source_title_id: str) -> CatalogMetadata:
        """One work as the candidate queue needs it, for the one source whose
        own identifier is what `titles.mangadex_id` holds.

        `catalog_snapshot` is imported here and not at module scope because
        `sync_service` imports the provider registry, which imports this
        module -- the same knot `mwx.py` unties the same way.

        `raw` is the payload as it arrived: relations are a MangaDex-only
        notion and are read from its `relationships` array, which no snapshot
        key could carry without inventing a schema for one source.
        """
        from app.services.sync_service import catalog_snapshot

        payload = await self.client.get_manga_detail(source_title_id)
        manga = payload.get("data") or {}
        if not manga.get("id"):
            raise LookupError(f"MangaDex не знает тайтл {source_title_id}")
        return CatalogMetadata(
            source_title_id=manga["id"],
            snapshot=catalog_snapshot(manga),
            raw=manga,
        )

    async def get_pages(self, source_chapter_id: str) -> ChapterPages:
        payload = await self.client.get_chapter_pages(source_chapter_id)
        base_url = payload.get("baseUrl", "")
        chapter = payload.get("chapter", {})
        content_hash = chapter.get("hash", "")
        pages = tuple(
            f"{base_url}/data/{content_hash}/{filename}"
            for filename in chapter.get("data", [])
        )
        return ChapterPages(source_chapter_id=source_chapter_id, pages=pages)

    async def close(self) -> None:
        await self.client.close()
