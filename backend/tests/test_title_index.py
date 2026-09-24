"""The catalogue read as columns must say exactly what it said as rows.

Three callers match source cards against the catalogue and each used to build
its own copy of this index out of ORM instances. They now share one loader that
reads four columns and a join instead, which on the development catalogue is
291 MB against 1238 MB -- but only if it agrees, on every shape of name the
column actually holds, with the rules in `title_match`.
"""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import StaticPool

from app.models.models import Author, Base, Title, TitleAuthor
from app.services.authors import author_keys
from app.services.title_index import load_name_index
from app.services.title_match import title_names


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _populate(db):
    """One row of every shape the three name columns are known to hold."""
    rows = [
        # The ordinary case, plus the same name repeated across columns: one
        # key, one reference, not three.
        Title(mangadex_id="local:1", title="Kaiju No. 8",
              localized_titles={"ru": "Кайдзю №8", "en": "Kaiju No. 8"},
              alt_titles=["Kaiju No. 8", "怪獣8号"]),
        # MangaDex writes alt_titles as a list of one-key dictionaries.
        Title(mangadex_id="local:2", title="Vinland Saga", localized_titles=None,
              alt_titles=[{"ja": "ヴィンランド・サガ"}, {"ru": "Сага о Винланде"}]),
        # A parser that answered with something other than text, and a name
        # that normalises to nothing at all.
        Title(mangadex_id="local:3", title="Berserk", localized_titles={"ru": None},
              alt_titles=[42, None, "   ", "!!!", "Берсерк"]),
        # Two works genuinely sharing a name: the index is a set of ids per key
        # and this is the case that makes the queue ask an administrator.
        Title(mangadex_id="local:4", title="Bleach", alt_titles=[]),
        Title(mangadex_id="local:5", title="BLEACH", alt_titles=None),
        # Nothing but a title, and no author at all.
        Title(mangadex_id="local:6", title="Уединённый", localized_titles={}),
    ]
    db.add_all(rows)
    await db.flush()
    author = Author(name="Naoya Matsumoto", role="story")
    other = Author(name="Makoto Yukimura", role="story")
    db.add_all([author, other])
    await db.flush()
    db.add_all([
        TitleAuthor(title_id=rows[0].id, author_id=author.id),
        TitleAuthor(title_id=rows[1].id, author_id=other.id),
        # One title, two authors: the keys of both belong to it.
        TitleAuthor(title_id=rows[1].id, author_id=author.id),
    ])
    await db.commit()
    return rows


async def _from_orm(db):
    titles = (await db.execute(
        select(Title).options(selectinload(Title.authors))
    )).scalars().all()
    names: dict[str, set[int]] = {}
    for title in titles:
        for name in title_names(title):
            names.setdefault(name, set()).add(title.id)
    authors = {title.id: author_keys(author.name for author in title.authors)
               for title in titles}
    return names, {title_id: keys for title_id, keys in authors.items() if keys}


@pytest.mark.asyncio
async def test_the_streamed_index_is_the_one_the_rows_would_have_built():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            await _populate(db)

            streamed = await load_name_index(db)

            assert streamed == await _from_orm(db)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_name_two_works_share_keeps_both_of_them():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)

            names, _ = await load_name_index(db)

        # Differing only in case, so `normalized_name` folds them together --
        # which is the whole reason the ambiguity queue exists.
        assert names["bleach"] == {rows[3].id, rows[4].id}
        assert names["kaijuno8"] == {rows[0].id}
        # Punctuation and whitespace are not names, and neither is an integer
        # a parser left in the column.
        assert "" not in names
        assert names["берсерк"] == {rows[2].id}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_title_with_no_author_is_absent_rather_than_empty():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)

            _, authors = await load_name_index(db)

        # `match_local_titles` reads this with `.get(id, set())`, so absent and
        # empty mean the same thing to it -- and on the real catalogue that is
        # thirty-eight thousand empty sets nobody looks at.
        assert rows[5].id not in authors
        assert author_keys(["Naoya Matsumoto"]) <= authors[rows[0].id]
        # Both authors of one work, not whichever row the join returned last.
        assert authors[rows[1].id] == author_keys(["Makoto Yukimura", "Naoya Matsumoto"])
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_empty_catalogue_is_two_empty_indexes():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            assert await load_name_index(db) == ({}, {})
            # And the session is still usable: a stream left half-read would
            # hold the connection and fail here instead.
            await db.commit()
    finally:
        await engine.dispose()
