from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    """Features a chapter source explicitly promises to support."""

    provides_pages: bool
    allows_embedding: bool
    allows_proxying: bool
    metadata_only: bool = False
    supported_languages: frozenset[str] = field(default_factory=frozenset)
    # How many chapters one `get_chapters` call may be asked for, or None when
    # the source has no pages to walk. Only MangaDex really paginates; every
    # other provider answers with a title's entire chapter list and then slices
    # it, so asking one of those for page two silently fetches page one again.
    chapter_page_size: int | None = 100


@dataclass(frozen=True, slots=True)
class SourceLimits:
    """Two queues per source, because a source is two machines.

    For 15 of the 18 MWX providers the chapter HTML and the page images come
    from different hosts. One semaphore for both meant a reader opening a
    chapter pushed the catalogue's own metadata requests out of the way, and a
    catalogue pass handed that reader pages two at a time.
    """

    html_slots: asyncio.Semaphore
    image_slots: asyncio.Semaphore

    @classmethod
    def create(cls, *, html: int, image: int) -> "SourceLimits":
        return cls(asyncio.Semaphore(html), asyncio.Semaphore(image))


@dataclass(frozen=True, slots=True)
class SourceChapter:
    """Provider-neutral representation of a single translated release."""

    source_id: str
    chapter_number: str
    language: str
    title: str | None = None
    volume_number: str | None = None
    translator: str | None = None
    pages_count: int = 0
    content_hash: str | None = None
    external_url: str | None = None


@dataclass(frozen=True, slots=True)
class ChapterBatch:
    items: tuple[SourceChapter, ...]
    total: int


@dataclass(frozen=True, slots=True)
class ChapterPages:
    source_chapter_id: str
    pages: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SourceTitleCandidate:
    source_id: str
    title: str
    cover_url: str | None = None


@runtime_checkable
class ChapterProvider(Protocol):
    key: str
    # Shown to readers picking which source to read a chapter from, so it is the
    # site's own name rather than the storage key.
    name: str
    capabilities: ProviderCapabilities

    async def get_chapters(
        self,
        source_title_id: str,
        *,
        languages: frozenset[str],
        limit: int = 100,
        offset: int = 0,
    ) -> ChapterBatch: ...

    async def get_pages(self, source_chapter_id: str) -> ChapterPages: ...

    async def close(self) -> None: ...


@runtime_checkable
class TitleSearchProvider(Protocol):
    async def search_titles(self, query: str, *, page: int = 1) -> tuple[SourceTitleCandidate, ...]: ...
