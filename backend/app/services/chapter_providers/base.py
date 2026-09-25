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


@dataclass(frozen=True, slots=True)
class CatalogMetadata:
    """One title as the catalogue candidate queue needs to see it.

    `snapshot` stays a plain dict rather than a typed object on purpose: it is
    persisted verbatim in `source_title_mappings.metadata_snapshot` and a later
    refresh decides what a source changed by comparing the stored keys field by
    field. A dataclass here would be a second place the key names live, and the
    day the two drift every stored row silently looks changed.

    `source_title_id` is what the mapping will be keyed by, so it must be the
    identifier that source's own `get_chapters` accepts -- a URL for MWX, a
    bare UUID for MangaDex. `raw` carries the untouched payload for a source
    that has richer machinery of its own to run afterwards.
    """

    source_title_id: str
    snapshot: dict
    raw: object = None


@runtime_checkable
class CatalogMetadataProvider(Protocol):
    """A source the candidate queue can ask about a whole title.

    Declaring it separates a source the queue can decide about from one it can
    only file away: a provider that reports chapters and nothing else has no
    name, no cover and no authors to match against, so a candidate for it is
    not a question the queue can answer.
    """

    # `fallback_title` is the name the queue already holds for this candidate,
    # offered for the case where the source answers about the work but never
    # names it -- a broken upstream parser, not a work without a name. It is a
    # last resort and never an override: a source that names the work itself
    # is always right about it, because the queue's name came from a listing
    # page while this one comes from the work's own page.
    async def catalog_metadata(
        self, source_title_id: str, *, fallback_title: str | None = None
    ) -> CatalogMetadata: ...


def may_create_titles(provider: object) -> bool:
    """Whether this source's description may stand as a title's only record.

    A second and separate question from `CatalogMetadataProvider`, because the
    two bars are different heights. Describing a work well enough to recognise
    it among the titles we already have is not the same as describing it well
    enough to be the only thing the catalogue ever knows about it. Nyora
    clears the first and not the second: its bridge reports covers as loopback
    URLs into a helper process whose port changes every run, so a title
    created from one would have no cover and no way to ever get one.

    The default is no. A source added later then maps quietly until someone
    has looked at what it actually reports, rather than quietly filling the
    catalogue with rows nobody meant to create.
    """
    return bool(getattr(provider, "may_create_titles", False))


@dataclass(frozen=True, slots=True)
class FeedEntry:
    """One work a source's updates page has just said something about.

    `candidate` rather than a flat set of fields because that is exactly what a
    candidate row is made of, so the code that files one reads as
    `entry.candidate.title` instead of copying three names across.

    `chapters` is not a second way to write releases -- `_sync_provider_records`
    merges logical chapters, decides `is_available`, carries `legacy_chapter_id`
    and recounts `chapter_counts_by_language`, and a feed that wrote its own
    rows would drift from all of it. It is a way to avoid a refresh: when every
    release the feed names is already stored, the title has nothing new and the
    source need not be asked again. A feed that reports works without naming
    their chapters -- which is most of them -- leaves the tuple empty, and the
    walker falls back to refreshing, which is what it does today anyway.
    """

    candidate: SourceTitleCandidate
    chapters: tuple[SourceChapter, ...] = ()


@runtime_checkable
class ReleaseFeedProvider(Protocol):
    """A source that can say which works it has just published to.

    A Protocol rather than a flag like `may_create_titles`, because the two
    say different kinds of thing. `may_create_titles` is a policy: the source
    is able to describe a title and we have decided whether to trust that
    description on its own. Here there is nothing to decide -- either the
    source has an updates page we know how to read or it has not, and having
    the method is that answer.

    Page numbering starts at 1 and walks backwards in time. There is no cursor
    to persist: a feed always starts at the newest release, and where to stop
    follows from what is already stored.
    """

    async def latest_releases(self, *, page: int = 1) -> tuple[FeedEntry, ...]: ...


@runtime_checkable
class TitleSearchProvider(Protocol):
    async def search_titles(self, query: str, *, page: int = 1) -> tuple[SourceTitleCandidate, ...]: ...
