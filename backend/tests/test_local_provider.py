import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Base,
    ChapterPage,
    LogicalChapter,
    SourceRelease,
    Team,
    Title,
)
from app.services.chapter_providers.local import LocalChapterProvider
from app.services.storage import LocalDiskStorage


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _provider(factory, tmp_path):
    return LocalChapterProvider(
        session_factory=factory,
        storage=LocalDiskStorage(tmp_path, public_origin="https://example.org"),
    )


async def _release(db, *, source_chapter_id="release-1", number="7", language="ru", available=True):
    title = Title(mangadex_id=f"title-{source_chapter_id}", title="Title")
    team = Team(slug="scans", name="Scans")
    db.add_all([title, team])
    await db.flush()
    logical = LogicalChapter(title_id=title.id, chapter_number=number, volume_number="2")
    db.add(logical)
    await db.flush()
    release = SourceRelease(
        logical_chapter_id=logical.id,
        source_key="local",
        source_chapter_id=source_chapter_id,
        language=language,
        translator="Scans",
        name="Глава 7",
        pages_count=3,
        team_id=team.id,
        is_available=available,
    )
    db.add(release)
    await db.flush()
    return title, release


@pytest.mark.asyncio
async def test_get_pages_returns_pages_in_position_order(tmp_path):
    engine, factory = await _factory()
    async with factory() as db:
        _, release = await _release(db)
        # Inserted out of order on purpose: page order is the position column,
        # never the row order.
        for position in (2, 0, 1):
            db.add(ChapterPage(
                release_id=release.id,
                position=position,
                storage_key=f"pages/{release.id}/{position}.jpg",
                content_hash=f"{position}" * 64,
                content_type="image/jpeg",
                byte_size=10,
                width=800,
                height=1200,
            ))
        await db.commit()

    pages = await _provider(factory, tmp_path).get_pages("release-1")

    assert pages.source_chapter_id == "release-1"
    assert pages.pages == tuple(
        f"https://example.org/api/uploads/pages/{page_id}/{digit * 64}"
        # Ids follow insertion order, so the middle page is the one inserted first.
        for page_id, digit in ((2, "0"), (3, "1"), (1, "2"))
    )
    await engine.dispose()


@pytest.mark.asyncio
async def test_get_pages_for_an_unknown_release_is_empty(tmp_path):
    engine, factory = await _factory()

    pages = await _provider(factory, tmp_path).get_pages("never-uploaded")

    assert pages.pages == ()
    await engine.dispose()


@pytest.mark.asyncio
async def test_get_chapters_reports_the_release_for_the_title(tmp_path):
    engine, factory = await _factory()
    async with factory() as db:
        title, _ = await _release(db)
        await db.commit()
        title_id = title.id

    batch = await _provider(factory, tmp_path).get_chapters(
        str(title_id), languages=frozenset({"ru", "en"})
    )

    assert batch.total == 1
    assert batch.items[0].source_id == "release-1"
    assert batch.items[0].chapter_number == "7"
    assert batch.items[0].volume_number == "2"
    assert batch.items[0].translator == "Scans"
    assert batch.items[0].pages_count == 3
    assert batch.items[0].published_at is not None
    # Own bytes, so nothing to send the reader away to.
    assert batch.items[0].external_url is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_get_chapters_filters_by_language_and_hides_withdrawn_releases(tmp_path):
    engine, factory = await _factory()
    async with factory() as db:
        title, _ = await _release(db, source_chapter_id="hidden", available=False)
        await db.commit()
        title_id = title.id
    provider = _provider(factory, tmp_path)

    hidden = await provider.get_chapters(str(title_id), languages=frozenset({"ru"}))
    other_language = await provider.get_chapters(str(title_id), languages=frozenset({"en"}))
    not_a_title_id = await provider.get_chapters("nyora-url", languages=frozenset({"ru"}))

    assert hidden.total == 0
    assert other_language.total == 0
    assert not_a_title_id.total == 0
    await engine.dispose()
