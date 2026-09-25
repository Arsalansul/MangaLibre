"""Who a source names, and what it says they did, are two separate answers.

The catalogue used to file everyone under "author" because every MWX source
gives one free-text field and no roles. MangaDex distinguishes them, and the
queue is about to carry MangaDex candidates, so the distinction has to survive
the trip through the snapshot.
"""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Author, Base, Title, TitleAuthor
from app.services.authors import link_authors


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _title(db):
    title = Title(mangadex_id="local:credits", title="Title", alt_titles=[])
    db.add(title)
    await db.flush()
    return title


async def _linked(db, title_id):
    rows = (await db.execute(
        select(Author).join(TitleAuthor, TitleAuthor.author_id == Author.id)
        .where(TitleAuthor.title_id == title_id)
    )).scalars().all()
    return sorted((row.name, row.role) for row in rows)


@pytest.mark.asyncio
async def test_a_source_that_knows_the_roles_has_them_recorded():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title = await _title(db)
            await link_authors(db, title.id, ["Asano Inio", "Ito Junji"], [
                {"name": "Asano Inio", "role": "author"},
                {"name": "Ito Junji", "role": "artist"},
            ])
            await db.commit()
            assert await _linked(db, title.id) == [
                ("Asano Inio", "author"), ("Ito Junji", "artist"),
            ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_source_that_says_nothing_about_roles_still_files_everyone_as_author():
    """Every MWX source is this case, so no stored row changes meaning."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title = await _title(db)
            await link_authors(db, title.id, ["Miura Kentaro"])
            await link_authors(db, title.id, ["Mori Kouji"], [])
            await db.commit()
            assert await _linked(db, title.id) == [
                ("Miura Kentaro", "author"), ("Mori Kouji", "author"),
            ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_credit_for_someone_the_source_did_not_name_attaches_no_one():
    """`names` is the one list, and it is also the matcher's author signal.

    Letting `credits` add people would let the author graph disagree with what
    `author_keys` compared, which is the signal that decided this title was
    this title in the first place.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            title = await _title(db)
            await link_authors(db, title.id, ["Oda Eiichiro"], [
                {"name": "Oda Eiichiro", "role": "author"},
                {"name": "Someone Else", "role": "artist"},
                {"name": "No Role"}, "not a credit at all",
            ])
            await db.commit()
            assert await _linked(db, title.id) == [("Oda Eiichiro", "author")]
    finally:
        await engine.dispose()
