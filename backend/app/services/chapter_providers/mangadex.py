from __future__ import annotations

from app.services.chapter_providers.base import (
    CatalogMetadata,
    ChapterBatch,
    ChapterPages,
    FeedEntry,
    ProviderCapabilities,
    SourceChapter,
    SourceTitleCandidate,
    parse_source_datetime,
)
from app.services.image_proxy import public_image_url
from app.services.mangadex_service import MangaDexService, mangadex_service


# One request per pass, and the most MangaDex will answer in one. A page of a
# hundred releases is worth perhaps sixty works; asking for less would mean two
# requests where the point of the pass is to make few.
FEED_PAGE_SIZE = 100


class MangaDexChapterProvider:
    key = "mangadex"
    name = "MangaDex"
    capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=True,
        # Pages reach the reader through this site now, not from an
        # At-Home node their browser talks to directly.
        allows_proxying=True,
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
            published_at=parse_source_datetime(
                attributes.get("publishAt") or attributes.get("readableAt")
            ),
        )

    async def latest_releases(self, *, page: int = 1) -> tuple[FeedEntry, ...]:
        """Everything MangaDex has just published, grouped by the work it is for.

        The source answers in chapters and the walker asks in works, so the
        page is folded: one entry per work, carrying every release of it this
        page named. A busy title publishing five languages at once is then one
        question about one title rather than five.

        Grouping preserves the order the feed gave, which is newest first --
        so a budget that runs out stops at the oldest thing on the page rather
        than somewhere arbitrary.

        `_extract_title` rather than a second reading of the same payload: a
        work filed from here has to carry the name it would have been imported
        under, or the queue shows one name and the catalogue another.
        """
        from app.services.sync_service import SyncService

        payload = await self.client.get_release_feed(
            limit=FEED_PAGE_SIZE,
            offset=(page - 1) * FEED_PAGE_SIZE,
            translated_language=sorted(self.capabilities.supported_languages),
        )
        works: dict[str, tuple[SourceTitleCandidate, list[SourceChapter]]] = {}
        for item in payload.get("data", []):
            manga = next(
                (
                    relation for relation in item.get("relationships", [])
                    if relation.get("type") == "manga" and relation.get("id")
                ),
                None,
            )
            if manga is None:
                # A chapter whose work the response did not expand. Nothing
                # here can be attributed, and inventing a work id would file a
                # candidate no later pass could ever match.
                continue
            entry = works.get(manga["id"])
            if entry is None:
                name = SyncService._extract_title(manga)["title"]
                if not name:
                    continue
                entry = works[manga["id"]] = (
                    SourceTitleCandidate(source_id=manga["id"], title=name), [],
                )
            entry[1].append(self._chapter(item))
        return tuple(
            FeedEntry(candidate=candidate, chapters=tuple(chapters))
            for candidate, chapters in works.values()
        )

    async def catalog_metadata(
        self, source_title_id: str, *, fallback_title: str | None = None
    ) -> CatalogMetadata:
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

        payload = await self.client.get_manga_detail(
            source_title_id, include_cover_gallery=True,
        )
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
        chapter = payload.get("chapter", {})
        # Only the chapter id and the file name go into the URL. The
        # baseUrl and hash in this same payload are what At-Home hands out
        # for the next quarter of an hour; /api/mangadex/images/ looks them
        # up again per request, so a page list that outlives them -- cached,
        # bookmarked, or just read slowly -- still resolves.
        pages = tuple(
            public_image_url(f"/api/mangadex/images/{source_chapter_id}/{filename}")
            for filename in chapter.get("data", [])
        )
        return ChapterPages(source_chapter_id=source_chapter_id, pages=pages)

    async def close(self) -> None:
        await self.client.close()
