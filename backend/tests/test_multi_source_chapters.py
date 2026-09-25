from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Base,
    Chapter,
    LogicalChapter,
    SourceRelease,
    SourceTitleMapping,
    Title,
)
from app.services.chapter_providers import (
    ChapterBatch,
    ChapterPages,
    ProviderCapabilities,
    SourceChapter,
)
from app.services.sync_service import SyncService


def test_chapter_sort_uses_dotted_sequence_components():
    from app.services.chapter_listing import chapter_sort_key

    chapters = [SimpleNamespace(chapter_number=number) for number in (
        "315.10", "315.1", "316", "315.9", "315.2",
    )]
    assert [chapter.chapter_number for chapter in sorted(chapters, key=chapter_sort_key)] == [
        "315.1", "315.2", "315.9", "315.10", "316",
    ]


class _Provider:
    key = "test-source"
    capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=True,
        allows_proxying=False,
        supported_languages=frozenset({"ru", "en"}),
    )

    async def get_chapters(self, source_title_id, *, languages, limit=100, offset=0):
        return ChapterBatch((), 0)

    async def get_pages(self, source_chapter_id):
        return ChapterPages(source_chapter_id, ())

    async def close(self):
        return None


def test_redirect_url_only_survives_for_releases_we_cannot_render():
    from app.services.chapter_listing import redirect_url

    proxied_capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=False,
        allows_proxying=True,
        supported_languages=frozenset({"ru"}),
    )
    # A proxied source stores the source URL as its chapter identifier; sending
    # it as external_url would bounce the reader to the scanlation site.
    proxied = SourceRelease(
        source_key="nyora-readmanga-ru",
        source_chapter_id="https://readmanga.example/eleceed/vol1/7",
        language="ru",
        pages_count=1,
        external_url="https://readmanga.example/eleceed/vol1/7",
    )
    # MangaDex hosts no pages for a MangaPlus release, so the publisher link is
    # the only way to read it.
    publisher_only = SourceRelease(
        source_key="mangadex",
        source_chapter_id="mangaplus-release",
        language="en",
        pages_count=0,
        external_url="https://mangaplus.shueisha.co.jp/viewer/1",
    )

    assert redirect_url(proxied, proxied_capabilities) is None
    assert redirect_url(publisher_only, _Provider.capabilities) == (
        "https://mangaplus.shueisha.co.jp/viewer/1"
    )


def test_releases_from_a_retired_source_are_not_served_at_all():
    from app.services.chapter_listing import registered_capabilities

    # Dropping a source leaves its rows behind. They must disappear from the
    # reader rather than fall back to their stored source URL, which would keep
    # redirecting readers to a site we deliberately stopped using.
    assert registered_capabilities("source-removed-from-this-build") is None
    assert registered_capabilities("mangadex") is not None


@pytest.mark.asyncio
async def test_provider_records_share_logical_chapter_across_translations():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        title = Title(mangadex_id="legacy-title", title="Title")
        db.add(title)
        await db.flush()
        legacy = Chapter(
            mangadex_id="release-ru",
            title_id=title.id,
            chapter_number="12",
            language="ru",
            pages_count=5,
        )
        db.add(legacy)
        await db.flush()

        service = SyncService(db, chapter_provider=_Provider())
        await service._sync_provider_records(
            "provider-title",
            title.id,
            [
                SourceChapter("release-ru", "12", "ru", pages_count=5),
                SourceChapter("release-en", "12", "en", pages_count=6),
            ],
            ("ru", "en"),
        )
        await db.commit()

        mappings = (await db.execute(select(SourceTitleMapping))).scalars().all()
        logical = (await db.execute(select(LogicalChapter))).scalars().all()
        releases = (await db.execute(select(SourceRelease))).scalars().all()

        assert [(row.source_key, row.source_title_id) for row in mappings] == [
            ("test-source", "provider-title")
        ]
        assert [(row.chapter_number, row.volume_number) for row in logical] == [("12", "")]
        assert {row.language for row in releases} == {"ru", "en"}
        assert {row.logical_chapter_id for row in releases} == {logical[0].id}
        assert legacy.logical_chapter_id == logical[0].id

    await engine.dispose()


@pytest.mark.asyncio
async def test_sources_disagreeing_about_the_volume_still_share_a_logical_chapter():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        title = Title(mangadex_id="legacy-title", title="Title")
        # MangaDex leaves the volume empty for most of Naruto; MangaLib fills it
        # in. While volume was part of the identity this pair produced two
        # logical chapters and the translations never merged.
        existing = LogicalChapter(title=title, chapter_number="4", volume_number="")
        db.add_all([title, existing])
        await db.commit()

        service = SyncService(db, chapter_provider=_Provider())
        await service._sync_provider_records(
            "provider-title",
            title.id,
            [SourceChapter("release-ru", "4", "ru", pages_count=5, volume_number="1")],
            ("ru", "en"),
        )
        await db.commit()

        logical = (await db.execute(select(LogicalChapter))).scalars().all()
        assert len(logical) == 1
        # The source that knows the volume fills it in, rather than forking.
        assert logical[0].volume_number == "1"

    await engine.dispose()


@pytest.mark.asyncio
async def test_missing_provider_release_is_marked_unavailable():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        title = Title(mangadex_id="legacy-title", title="Title")
        logical = LogicalChapter(title=title, chapter_number="1", volume_number="")
        release = SourceRelease(
            logical_chapter=logical,
            source_key="test-source",
            source_chapter_id="gone",
            language="ru",
            pages_count=2,
        )
        db.add_all([title, logical, release])
        await db.commit()

        service = SyncService(db, chapter_provider=_Provider())
        await service._sync_provider_records(
            "provider-title",
            title.id,
            [],
            ("ru", "en"),
        )
        await db.commit()

        assert release.is_available is False

    await engine.dispose()


@pytest.mark.asyncio
async def test_sync_local_title_resolves_active_provider_mapping():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        title = Title(mangadex_id="legacy-title", title="Title")
        title.source_mappings.append(SourceTitleMapping(
            source_key="test-source",
            source_title_id="provider-title",
        ))
        db.add(title)
        await db.commit()

        service = SyncService(db, chapter_provider=_Provider())
        calls = []

        async def sync(source_title_id, title_id):
            calls.append((source_title_id, title_id))
            return 4

        service.sync_provider_releases = sync
        assert await service.sync_title_chapters(title.id) == 4
        assert calls == [("provider-title", title.id)]

    await engine.dispose()


async def _mapping_after(outcome):
    """Ask one source about one title, and hand back what it left on the row."""
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            title = Title(mangadex_id="legacy-title", title="Title")
            title.source_mappings.append(SourceTitleMapping(
                source_key="test-source", source_title_id="provider-title",
            ))
            db.add(title)
            await db.commit()

            service = SyncService(db, chapter_provider=_Provider())
            service.sync_provider_releases = outcome
            try:
                await service.sync_title_chapters(title.id)
            except Exception:
                # What every caller does before it decides what the failure
                # means -- `catalog.py`, `source_feeds.py` and the sweep alike.
                await db.rollback()
            return await db.scalar(select(SourceTitleMapping))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_asking_a_source_about_a_title_records_when_it_was_asked():
    """The one clock a sweep can order by.

    It was wound in `catalog.py` alone, by the path a reader opening a page
    takes, and only for MWX. So a title nobody opened carried no mark at all,
    and a title the feed had just refreshed looked exactly like one that had
    never been asked about. Ordering a sweep by it needs every path that asks
    to wind it -- which is here, where the asking is.
    """
    async def answered(source_title_id, title_id):
        return 4

    assert (await _mapping_after(answered)).chapters_refreshed_at is not None


@pytest.mark.asyncio
async def test_a_source_that_did_not_answer_is_not_recorded_as_having_answered():
    """Otherwise a dead source would quietly report itself up to date.

    The stamp is set before the request and carried out by the commit the sync
    itself makes, so a failure takes it back with the rollback the caller does
    anyway. The reader's "refresh pending" flag reads this same column, and it
    would be a lie on every broken mapping.
    """
    async def refused(source_title_id, title_id):
        raise RuntimeError("source is down")

    assert (await _mapping_after(refused)).chapters_refreshed_at is None
