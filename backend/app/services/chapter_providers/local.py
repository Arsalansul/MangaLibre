"""Chapters this site hosts itself, exposed as just another source.

Making own storage a provider is the whole point: the reader, the source picker,
merging by chapter number, read progress and the read markers all keep working
without learning that some chapters are ours.

Unlike every other provider this one talks to the database instead of HTTP. It
opens its own session per call -- the provider protocol says nothing about
sessions because no other implementation has any use for one, and threading a
session through it would make every remote provider carry an argument it ignores.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import selectinload

from app.database.session import async_session
from app.models.models import LogicalChapter, SourceRelease
from app.services.chapter_providers.base import (
    ChapterBatch,
    ChapterPages,
    ProviderCapabilities,
    SourceChapter,
)
from app.services.storage import StorageBackend, get_storage

SOURCE_KEY = "local"


class LocalChapterProvider:
    key = SOURCE_KEY
    name = "MangaLibre"
    capabilities = ProviderCapabilities(
        provides_pages=True,
        # Our own bytes on our own origin: nothing to negotiate with, so the
        # in-app reader can embed them and the proxy is free to touch them.
        allows_embedding=True,
        allows_proxying=True,
        metadata_only=False,
        # Every language the catalogue speaks -- a team uploads in whichever one
        # it translates into, and none of them is refused here.
        supported_languages=frozenset({"ru", "en", "ja", "ko", "zh"}),
        # One query already reads every release; paging would only repeat it.
        chapter_page_size=None,
    )

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker | None = None,
        storage: StorageBackend | None = None,
    ) -> None:
        self._session_factory = session_factory or async_session
        self._storage = storage

    @property
    def storage(self) -> StorageBackend:
        # Resolved on use rather than at construction: the provider is built at
        # import time, before settings are worth reading for anything.
        if self._storage is None:
            self._storage = get_storage()
        return self._storage

    async def get_chapters(
        self,
        source_title_id: str,
        *,
        languages: frozenset[str],
        limit: int = 100,
        offset: int = 0,
    ) -> ChapterBatch:
        try:
            title_id = int(source_title_id)
        except (TypeError, ValueError):
            return ChapterBatch((), 0)

        query = (
            select(SourceRelease, LogicalChapter)
            .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
            .where(
                LogicalChapter.title_id == title_id,
                SourceRelease.source_key == SOURCE_KEY,
                # A release the team has hidden must stay hidden: the background
                # provider refresh marks anything missing from this list
                # unavailable, so returning it here would un-hide it every day.
                SourceRelease.is_available.is_(True),
            )
            .order_by(SourceRelease.id)
        )
        if languages:
            query = query.where(SourceRelease.language.in_(languages))

        async with self._session_factory() as db:
            rows = (await db.execute(query)).all()

        items = tuple(
            SourceChapter(
                source_id=release.source_chapter_id,
                chapter_number=logical.chapter_number,
                language=release.language,
                title=release.name,
                volume_number=logical.volume_number or None,
                translator=release.translator,
                pages_count=release.pages_count,
                published_at=release.published_at or release.created_at,
            )
            for release, logical in rows
        )
        return ChapterBatch(items=items[offset:offset + limit], total=len(items))

    async def get_pages(self, source_chapter_id: str) -> ChapterPages:
        async with self._session_factory() as db:
            release = await db.scalar(
                select(SourceRelease)
                .where(
                    SourceRelease.source_key == SOURCE_KEY,
                    SourceRelease.source_chapter_id == source_chapter_id,
                )
                .options(selectinload(SourceRelease.pages))
            )
            pages = sorted(release.pages, key=lambda page: page.position) if release else []

        return ChapterPages(
            source_chapter_id=source_chapter_id,
            pages=tuple(
                self.storage.public_url(
                    page.storage_key,
                    content_hash=page.content_hash,
                    page_id=page.id,
                )
                for page in pages
            ),
        )

    async def close(self) -> None:
        # The session factory is the application's own and outlives the provider.
        return None
