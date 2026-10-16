"""Which chapters of a title we can actually serve, and from which source.

The chapter list and the reading shelf ask the same question, and answering it
in two places is how the shelf came to be blind to every title we do not also
carry on MangaDex: it read the legacy `chapters` mirror while the chapter page
had already moved on to stored releases.
"""

import re
from typing import List, Optional, Union

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Chapter, LogicalChapter, SourceRelease
from app.schemas.schemas import ChapterResponse
from app.services.chapter_providers import (
    ChapterProvider,
    ProviderCapabilities,
    chapter_provider_registry,
)


LOCAL_SOURCE_KEY = "local"


def translation_key(source_key: str, team_id: Optional[int]) -> str:
    """Which translation a release belongs to, as one opaque string.

    A source is a site; a translation is who did the work. For anything fetched
    from elsewhere the two collapse into one thing -- MangaDex names a
    scanlation group in a free-text field and there is nothing of ours behind
    that name, so the site is as fine a grain as we can offer. For our own
    storage they do not collapse: `local` is not a translator, it is a shelf,
    and two teams putting the same title on it are two translations a reader has
    to be able to choose between.

    Deliberately not applied to external sources by their group string. A
    MangaDex title routinely carries a dozen groups with partial coverage each,
    and shattering a 1191-chapter list into a dozen fragments would cost every
    reader something to serve a case none of them asked for.
    """
    if source_key == LOCAL_SOURCE_KEY and team_id:
        return f"{LOCAL_SOURCE_KEY}:{team_id}"
    return source_key


def registered_provider(source_key: str) -> Optional[ChapterProvider]:
    """The provider owning a release, or None once it is gone from the build."""
    try:
        return chapter_provider_registry.get(source_key)
    except LookupError:
        return None


def registered_capabilities(source_key: str) -> Optional[ProviderCapabilities]:
    """Capabilities of the provider owning a release, or None once it is gone.

    Releases outlive the source that produced them: dropping a provider from the
    build leaves its rows behind. Such a release cannot be served вЂ” nothing can
    fetch its pages вЂ” and its stored source URL is not a fallback, because
    handing it to the reader would keep redirecting readers to a site we
    deliberately stopped using.
    """
    provider = registered_provider(source_key)
    return provider.capabilities if provider is not None else None


def readable_title_clause(title_id):
    """SQL policy for titles that have at least one chapter we can serve.

    Keep discovery on the same side of the provider boundary as
    ``stored_title_chapters``: imported chapter-count hints describe an
    upstream catalogue, while these two local stores describe chapters the
    current build can actually offer.  ``EXISTS`` deliberately answers only
    whether a title is readable, so shelves do not count every chapter before
    applying their limit.
    """
    registered_sources = tuple(chapter_provider_registry.keys())
    release_exists = exists(
        select(1)
        .select_from(SourceRelease)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .where(
            LogicalChapter.title_id == title_id,
            SourceRelease.is_available.is_(True),
            SourceRelease.source_key.in_(registered_sources),
        )
    )
    legacy_chapter_exists = exists(
        select(1).select_from(Chapter).where(Chapter.title_id == title_id)
    )
    return or_(release_exists, legacy_chapter_exists)


def redirect_url(release: SourceRelease, capabilities: ProviderCapabilities) -> Optional[str]:
    """Return an external link only when the release is unreadable in our reader.

    The frontend treats any `external_url` as "open the source in a new tab", so
    it must stay empty whenever `/release/{id}/pages` can serve the chapter.
    MangaDex records a publisher URL (MangaPlus) for chapters it hosts no pages
    for, while a proxied source such as Nyora keeps the source URL purely as its
    identifier вЂ” deciding per release keeps both correct without a re-sync.
    """
    if not release.external_url or not release.pages_count:
        return release.external_url
    if capabilities.provides_pages and (capabilities.allows_embedding or capabilities.allows_proxying):
        return None
    return release.external_url


def chapter_sort_key(chapter: Union[ChapterResponse, Chapter]):
    """Natural chapter order: 315.1, 315.2, ..., 315.9, 315.10."""
    number = (chapter.chapter_number or "").strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)*)", number)
    if match:
        return (0, tuple(int(part) for part in match.group(1).split(".")), number)
    prefix = re.match(r"^(\d+)", number)
    if prefix:
        return (0, (int(prefix.group(1)),), number)
    return (1, (0,), number)


async def stored_title_chapters(
    db: AsyncSession,
    title_id: int,
    *,
    language: Optional[str] = None,
    for_chapter: Optional[int] = None,
    source: Optional[str] = None,
) -> List[Union[ChapterResponse, Chapter]]:
    """The title's chapters as the reader would see them, sorted by number.

    Reads nothing from the network: callers that want fresh chapters sync first.
    """
    release_query = (
        select(SourceRelease, LogicalChapter)
        .join(LogicalChapter, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .where(
            LogicalChapter.title_id == title_id,
            SourceRelease.is_available.is_(True),
        )
    )
    if language:
        release_query = release_query.where(SourceRelease.language == language)
    # Discard releases left behind by a retired source before anything else: a
    # source with hundreds of stored chapters would otherwise still win the
    # coverage vote below and hide the sources we do serve.
    readable_rows = [
        (release, logical, capabilities)
        for release, logical in (await db.execute(release_query)).all()
        if (capabilities := registered_capabilities(release.source_key)) is not None
    ]

    # A work can have several translations for the same language. Choose the one
    # with the greatest unique logical-chapter coverage, so a manually synced
    # source augments MangaDex instead of being hidden by legacy rows.
    coverage: dict[tuple[str, str], set[int]] = {}
    for release, logical, _ in readable_rows:
        key = translation_key(release.source_key, release.team_id)
        coverage.setdefault((release.language, key), set()).add(logical.id)
    preferred: dict[str, str] = {}
    for (release_language, key), logical_ids in coverage.items():
        previous = preferred.get(release_language)
        if previous is None or len(logical_ids) > len(coverage[(release_language, previous)]):
            preferred[release_language] = key

    # A reader arriving on a chapter has already chosen its source, whether by
    # picking one or by following a saved link. Honour that choice over the vote,
    # or the chapter they asked for would be missing from its own chapter list.
    if for_chapter is not None:
        for release, _, _ in readable_rows:
            if (release.legacy_chapter_id or -release.id) == for_chapter:
                preferred[release.language] = translation_key(release.source_key, release.team_id)
                break

    # An explicit pick from the title page wins over both. It only applies to the
    # languages that source actually publishes in, so asking for an English-only
    # source does not empty the Russian tab.
    if source is not None:
        for release_language in list(preferred):
            if (release_language, source) in coverage:
                preferred[release_language] = source

    chapters = []
    for release, logical, capabilities in readable_rows:
        key = translation_key(release.source_key, release.team_id)
        if preferred.get(release.language) != key:
            continue
        chapters.append(ChapterResponse(
            # Negative values let the existing route keep a numeric ID for a
            # source-only release while avoiding collisions with legacy rows.
            id=release.legacy_chapter_id or -release.id,
            mangadex_id=release.source_chapter_id,
            title_id=title_id,
            chapter_number=logical.chapter_number,
            name=release.name,
            volume_number=logical.volume_number or None,
            translator=release.translator,
            language=release.language,
            pages_count=release.pages_count,
            external_url=redirect_url(release, capabilities),
            published_at=release.published_at,
            release_id=release.id,
            source_key=release.source_key,
            translation_key=key,
            legacy_chapter_id=release.legacy_chapter_id,
            logical_chapter_id=logical.id,
        ))

    # Compatibility for databases not yet backfilled into source_releases.
    if not chapters:
        chapter_query = select(Chapter).where(Chapter.title_id == title_id)
        if language:
            chapter_query = chapter_query.where(Chapter.language == language)
        chapters = (await db.execute(chapter_query.order_by(Chapter.chapter_number))).scalars().all()

    return sorted(chapters, key=chapter_sort_key)
