"""Taking back 1052 seeds that were a source's placeholder, and nothing else.

Every case here is about the blast radius. The repair rewrites the public
rating of the rows it touches, so what it must not touch is the interesting
half: 6230 genuine single-vote MangaDex titles and 91055 rows that were asked
and had nothing to report.
"""

from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, Title, UserRating
from app.scripts.clear_placeholder_rating_seeds import clear_placeholders

CHECKED = datetime(2026, 9, 22, 10, 0, tzinfo=timezone.utc)


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seeded(db, name, *, source, value, count, rating=None):
    title = Title(
        mangadex_id=f"local:{name}", title=name,
        rating_seed=value, rating_seed_count=count, rating_seed_source=source,
        rating_seed_source_url=f"https://example.net/{name}",
        rating_seed_checked_at=CHECKED,
        rating=value if rating is None else rating, rating_count=count,
    )
    db.add(title)
    await db.flush()
    await db.commit()
    return title


@pytest.mark.asyncio
async def test_the_placeholder_seed_is_taken_back_and_the_title_requeued():
    """Both halves, because either alone leaves the catalogue wrong.

    Clearing the columns without the stamp means nothing ever asks again.
    Clearing the stamp without `rebuild_title_rating` means the title still
    reads 10.0 on every page it appears on until the pass reaches it.
    """
    engine, sessions = await _factory()
    try:
        async with sessions() as db:
            title = await _seeded(db, "Geko", source="Manga Geko", value=10.0, count=1)
            cleared = await clear_placeholders(db)

        assert cleared == {"Manga Geko": 1}
        async with sessions() as db:
            repaired = await db.get(Title, title.id)
            assert repaired.rating_seed is None
            assert repaired.rating_seed_count == 0
            assert repaired.rating_seed_source is None
            assert repaired.rating_seed_source_url is None
            assert repaired.rating_seed_checked_at is None
            assert (repaired.rating, repaired.rating_count) == (0.0, 0)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_genuine_single_vote_from_mangadex_is_left_alone():
    """The reason this filters on the source and not on the count.

    MangaDex's seeds come from a published statistics endpoint, never from
    the parser the floor was added to, and 6230 of its titles genuinely have
    one vote. A count-only predicate would take every one of them.
    """
    engine, sessions = await _factory()
    try:
        async with sessions() as db:
            title = await _seeded(db, "Dex", source="MangaDex", value=9.0, count=1)
            assert await clear_placeholders(db) == {}

        async with sessions() as db:
            assert (await db.get(Title, title.id)).rating_seed == 9.0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_title_that_was_asked_and_had_nothing_is_not_asked_again():
    """Ninety-one thousand rows sit at count zero, and they are not a defect.

    They are titles a source was asked about and answered nothing for.
    Clearing their stamp would put the whole catalogue back in a queue that
    moves at forty titles per ten minutes.
    """
    engine, sessions = await _factory()
    try:
        async with sessions() as db:
            title = Title(mangadex_id="local:Empty", title="Empty",
                          rating_seed_count=0, rating_seed_checked_at=CHECKED)
            db.add(title)
            await db.commit()
            assert await clear_placeholders(db) == {}

        async with sessions() as db:
            assert (await db.get(Title, title.id)).rating_seed_checked_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_local_votes_survive_the_repair():
    """What `rebuild_title_rating` is for, rather than writing 0.0 directly.

    A title can have been read and voted on in the months since it was
    seeded. The seed goes; the readers' votes are the rating that remains.
    """
    engine, sessions = await _factory()
    try:
        async with sessions() as db:
            title = await _seeded(db, "Voted", source="Manga Geko",
                                  value=10.0, count=1)
            db.add_all([
                UserRating(title_id=title.id, user_id=user, score=score)
                for user, score in ((1, 7), (2, 9))
            ])
            await db.commit()
            await clear_placeholders(db)

        async with sessions() as db:
            repaired = await db.get(Title, title.id)
            assert (repaired.rating, repaired.rating_count) == (8.0, 2)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_dry_run_writes_nothing():
    engine, sessions = await _factory()
    try:
        async with sessions() as db:
            title = await _seeded(db, "Geko", source="Manga Geko", value=10.0, count=1)
            # Read before the rollback: it expires every instance in the
            # session, so reaching for `title.id` afterwards is a refresh
            # against a connection the rollback has already unwound.
            title_id = title.id
            assert await clear_placeholders(db, dry_run=True) == {"Manga Geko": 1}

        async with sessions() as db:
            assert (await db.get(Title, title_id)).rating_seed == 10.0
    finally:
        await engine.dispose()
