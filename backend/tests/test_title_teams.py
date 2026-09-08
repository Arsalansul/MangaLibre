"""The teams a title's own page names, and the link to each.

A team hosts its chapters here in exchange for being found, and the title page
is where readers land. Until this endpoint existed nothing there said who
translated the chapters or led anywhere near the team's page.
"""
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.catalog import get_title_teams
from app.models.models import Base, LogicalChapter, SourceRelease, Team, Title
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


async def _release(db, title, team, number, *, source_key="local", available=True):
    logical = LogicalChapter(title_id=title.id, chapter_number=number)
    db.add(logical)
    await db.flush()
    db.add(SourceRelease(
        logical_chapter_id=logical.id,
        source_key=source_key,
        source_chapter_id=f"{source_key}-{title.id}-{number}",
        language="ru",
        pages_count=1,
        is_available=available,
        team_id=team.id if team else None,
    ))
    await db.commit()


@pytest.mark.asyncio
async def test_a_title_names_the_teams_whose_chapters_are_on_it(tmp_path):
    """Ordered by how much of the title each team actually carries."""
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            title = Title(mangadex_id="md-1", title="Oneul man Saneun Gisa")
            busy = Team(slug="busy", name="Busy", is_verified=True, avatar_url="/api/uploads/teams/1/avatar/a.png")
            quiet = Team(slug="quiet", name="Quiet")
            db.add_all([title, busy, quiet])
            await db.commit()
            await _release(db, title, busy, "1")
            await _release(db, title, busy, "2")
            await _release(db, title, quiet, "3")

            teams = await get_title_teams(title.id, db, storage)

            assert [(team.slug, team.chapters_count) for team in teams] == [("busy", 2), ("quiet", 1)]
            assert teams[0].is_verified is True
            # Stored site-relative, served absolute: the reader may be on another origin.
            assert teams[0].avatar_url == "https://example.org/api/uploads/teams/1/avatar/a.png"
            assert teams[1].avatar_url is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_only_chapters_hosted_here_put_a_team_on_the_page(tmp_path):
    """A release a team hid stays hidden, and a source with no team of ours
    behind it has no page to link to -- so neither names anybody."""
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            title = Title(mangadex_id="md-2", title="Bleach")
            team = Team(slug="scans", name="Scans")
            db.add_all([title, team])
            await db.commit()
            await _release(db, title, team, "1", available=False)
            await _release(db, title, None, "2", source_key="mangadex")

            assert await get_title_teams(title.id, db, storage) == []
    finally:
        await engine.dispose()
