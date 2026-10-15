"""Choosing between two teams that translated the same title.

`local` is a shelf, not a translator. Until translations were keyed by team,
two teams uploading the same work collapsed into one option called "MangaLibre"
and their chapters came back interleaved in a single list -- the reader could
see both translations but could not choose one, and could not tell which row
came from whom.
"""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.catalog import get_chapter_sources, get_next_chapter, get_title_sources
from app.models.models import Base, LogicalChapter, SourceRelease, Team, Title
from app.services.chapter_listing import stored_title_chapters, translation_key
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


async def _logical(db, title, number):
    """Chapter 2 of a title is one row however many teams have released it."""
    logical = await db.scalar(
        select(LogicalChapter).where(
            LogicalChapter.title_id == title.id,
            LogicalChapter.chapter_number == number,
        )
    )
    if logical is None:
        logical = LogicalChapter(title_id=title.id, chapter_number=number)
        db.add(logical)
        await db.flush()
    return logical


async def _release(db, logical, team, *, source_key="local"):
    """One team's release of an already-existing logical chapter."""
    release = SourceRelease(
        logical_chapter_id=logical.id,
        source_key=source_key,
        source_chapter_id=f"{source_key}-{team.slug if team else 'none'}-{logical.chapter_number}",
        language="ru",
        translator=team.name if team else None,
        pages_count=1,
        is_available=True,
        team_id=team.id if team else None,
    )
    db.add(release)
    await db.flush()
    return release


async def _two_teams(db):
    title = Title(mangadex_id="md-1", title="Oneul man Saneun Gisa")
    fast = Team(slug="fast", name="Fast", is_verified=True, avatar_url="/api/uploads/teams/1/avatar/a.png")
    slow = Team(slug="slow", name="Slow")
    db.add_all([title, fast, slow])
    await db.commit()
    return title, fast, slow


def test_only_our_own_shelf_splits_by_team():
    """An external group name is not a translation we can point anywhere."""
    assert translation_key("local", 7) == "local:7"
    # A pre-team upload, and every site we fetch from, stay one translation each.
    assert translation_key("local", None) == "local"
    assert translation_key("mangadex", None) == "mangadex"
    assert translation_key("mangadex", 7) == "mangadex"


@pytest.mark.asyncio
async def test_two_teams_on_one_title_are_two_choices(tmp_path):
    """Not one "MangaLibre" holding both, which is nothing to choose between."""
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            title, fast, slow = await _two_teams(db)
            logicals = [await _logical(db, title, number) for number in ("1", "2", "3")]
            for logical in logicals:
                await _release(db, logical, fast)
            # The one chapter both teams did: a shared logical chapter, so the
            # counts below are of coverage and not of rows.
            await _release(db, logicals[0], slow)
            await db.commit()

            sources = await get_title_sources(title.id, db, storage)

        assert [(s.translation_key, s.source_name, s.chapters_count) for s in sources] == [
            (f"local:{fast.id}", "Fast", 3),
            (f"local:{slow.id}", "Slow", 1),
        ]
        # The row carries the team's own page, which is the whole reason a team
        # uploads here rather than anywhere else.
        assert sources[0].team_slug == "fast"
        assert sources[0].team_is_verified is True
        assert sources[0].team_avatar_url == "https://example.org/api/uploads/teams/1/avatar/a.png"
        assert sources[1].team_avatar_url is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_chapter_list_holds_one_team_at_a_time(tmp_path):
    """Interleaving two teams' chapters shows a list nobody translated."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title, fast, slow = await _two_teams(db)
            shared = await _logical(db, title, "1")
            await _release(db, shared, fast)
            await _release(db, shared, slow)
            await _release(db, await _logical(db, title, "2"), fast)
            await db.commit()

            # No pick: the wider coverage wins, as it did before teams existed.
            default = await stored_title_chapters(db, title.id)
            assert [c.translator for c in default] == ["Fast", "Fast"]

            chosen = await stored_title_chapters(db, title.id, source=f"local:{slow.id}")
            assert [(c.chapter_number, c.translator) for c in chosen] == [("1", "Slow")]
            assert chosen[0].translation_key == f"local:{slow.id}"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_reader_can_swap_to_the_other_team_mid_chapter(tmp_path):
    """Both teams' takes on the open chapter, each named and each linked."""
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            title, fast, slow = await _two_teams(db)
            shared = await _logical(db, title, "1")
            reading = await _release(db, shared, fast)
            await _release(db, shared, slow)
            await db.commit()

            options = await get_chapter_sources(title.id, -reading.id, db, storage)

        assert [(o.source_name, o.team_slug) for o in options] == [("Fast", "fast"), ("Slow", "slow")]
        assert {o.translation_key for o in options} == {f"local:{fast.id}", f"local:{slow.id}"}
        assert options[0].release_id == reading.id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_team_missing_this_chapter_still_shows_in_the_picker(tmp_path):
    """Dropping it reads as the team being gone, not as one chapter missing."""
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            title, fast, slow = await _two_teams(db)
            await _release(db, await _logical(db, title, "1"), slow)
            reading = await _release(db, await _logical(db, title, "2"), fast)
            await db.commit()

            options = await get_chapter_sources(title.id, -reading.id, db, storage)

        # Unavailable rows sink below the ones a reader can actually pick.
        assert [(o.source_name, o.chapter_id is None) for o in options] == [
            ("Fast", False),
            ("Slow", True),
        ]
        assert options[1].pages_count == 0
        assert options[1].release_id is None
        assert options[1].team_slug == "slow"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_end_of_a_partial_translation_is_not_the_end_of_the_title():
    """A team stopping at 2 of 3 used to strand the reader on chapter 2."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title, fast, slow = await _two_teams(db)
            for number in ("1", "2", "3"):
                await _release(db, await _logical(db, title, number), fast)
            last_of_slow = await _release(db, await _logical(db, title, "2"), slow)
            await db.commit()

            handoff = await get_next_chapter(title.id, -last_of_slow.id, db)

        assert handoff is not None
        assert (handoff.chapter_number, handoff.translator) == ("3", "Fast")
        assert handoff.translation_key == f"local:{fast.id}"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_reader_is_not_moved_off_a_translation_that_goes_on():
    """Handing over is a last resort, not a preference for the bigger team."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title, fast, slow = await _two_teams(db)
            shared = await _logical(db, title, "1")
            here = await _release(db, shared, slow)
            await _release(db, shared, fast)
            following = await _logical(db, title, "2")
            await _release(db, following, fast)
            await _release(db, following, slow)
            await db.commit()

            following_chapter = await get_next_chapter(title.id, -here.id, db)
            # Chapter 2 exists in both; the one the reader is already reading wins.
            assert following_chapter.translator == "Slow"

            assert await get_next_chapter(title.id, -following_chapter.release_id, db) is None
    finally:
        await engine.dispose()
