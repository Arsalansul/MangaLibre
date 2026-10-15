"""Reading a rating off a source, and draining the queue of titles to read.

The parser cases come first. They are where a source's own markup is taken at
face value, and the last two are there because one source's markup was a
placeholder that 1027 titles were seeded from.
"""

from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, SourceTitleMapping, Title
from app.services import rating_seed
from app.services.chapter_providers.mwx import aggregate_rating_from_html
from app.services.rating_seed import RatingSeedImporter, seed_ratings


def test_schema_rating_is_normalized_to_ten_points():
    page = """
    <meta content="5" itemprop="bestRating">
    <meta itemprop="ratingValue" content="4.12">
    <meta content="193" itemprop="ratingCount">
    """
    assert aggregate_rating_from_html(page) == (8.24, 193)


def test_encoded_json_rating_is_supported():
    page = (
        "&quot;aggregateRating&quot;:{&quot;bestRating&quot;:5,"
        "&quot;ratingValue&quot;:3.85,&quot;ratingCount&quot;:13}"
    )
    assert aggregate_rating_from_html(page) == (7.7, 13)


def test_missing_vote_count_is_not_a_seed():
    assert aggregate_rating_from_html('<meta itemprop="ratingValue" content="9.8">') is None


def test_a_single_vote_is_not_an_aggregate():
    """Manga Geko's markup, copied from a live page.

    Every one of its title pages carries this exact block -- the maximum
    score, one vote -- beside the words "After 20 chapters ratings will be
    unlocked". Read at face value it normalizes to a perfect 10, and it is
    how 1027 titles came to be seeded at exactly (10.0, 1).
    """
    page = """
    <meta itemprop="ratingValue" content="5">
    <meta itemprop="ratingCount" content="1">
    <meta itemprop="bestRating" content="5">
    """
    assert aggregate_rating_from_html(page) is None


def test_two_votes_are_enough():
    """The floor is where the placeholder stops, not a quality bar.

    MangaPoisk and YaoiPoisk have never published a count below two, so
    raising this further would start discarding ratings that are real.
    """
    page = """
    <meta itemprop="ratingValue" content="5">
    <meta itemprop="ratingCount" content="2">
    <meta itemprop="bestRating" content="5">
    """
    assert aggregate_rating_from_html(page) == (10.0, 2)


# ------------------------------------------------- the queue, and draining it
#
# A Title is born with `rating_seed_checked_at` NULL and a partial index points
# at it, so the queue has always been automatic. Until now nothing drained it
# but a script somebody ran once. These cases are about the drain, and mostly
# about the one property that keeps it moving: every title it looks at comes
# back stamped, whether or not there was anything to read.

RATED = "mwx-mangapoisk"
UNRATED = "mwx-weebcentral"


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _title(db, source_key=RATED, name="Work", *, content_rating="safe"):
    """A title with one mapping, written the way every import path writes it.

    Flush rather than commit between the two, because that is the property the
    whole schedule rests on: a title and its first mapping arrive together, so
    this queue never holds one whose sources have not landed yet.
    """
    title = Title(mangadex_id=f"local:{name}", title=name,
                  content_rating=content_rating)
    db.add(title)
    await db.flush()
    db.add(SourceTitleMapping(
        title_id=title.id, source_key=source_key,
        source_title_id=f"{source_key}/{title.id}",
    ))
    await db.flush()
    await db.commit()
    return title


def _answers(rating, asked):
    async def _fetch(self, mapping):
        asked.append(mapping.source_key)
        return rating

    return patch.object(RatingSeedImporter, "_fetch", _fetch)


async def _pending(db):
    return (await db.scalars(
        select(Title.id).where(Title.rating_seed_checked_at.is_(None))
    )).all()


@pytest.mark.asyncio
async def test_a_title_no_source_can_rate_is_asked_once_and_never_again():
    """The property that stops the queue wedging at its own head.

    Stamping only titles that were actually asked about reads like the
    careful thing to do, and it would livelock this pass completely: the
    selection is `ORDER BY id LIMIT 1`, so the lowest-id title nobody can
    rate would be selected again on the very next call, for ever, and every
    tick after it would do nothing at all. Roughly 71000 titles in the
    catalogue today have no rating source, and one of them is the lowest id.
    """
    engine, sessions = await _factory()
    asked = []
    try:
        async with sessions() as db:
            await _title(db, source_key=UNRATED, name="Unratable")
            await _title(db, source_key=UNRATED, name="Also unratable")
            with _answers((8.0, 50), asked):
                first = await RatingSeedImporter(interval=0).process_next(db)
                second = await RatingSeedImporter(interval=0).process_next(db)

        assert asked == []
        assert first["seeded"] is False
        # The second call moved on rather than handing back the first title.
        assert second["title_id"] != first["title_id"]
        async with sessions() as db:
            assert await _pending(db) == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_tick_stops_at_its_budget_rather_than_at_the_end_of_the_queue():
    """The budget is politeness, not throughput.

    Every title here is an HTTP request to a third party through the same two
    html slots a reader queues on, so a tick that drained the queue would be a
    backfill nobody asked for.
    """
    engine, sessions = await _factory()
    try:
        async with sessions() as db:
            for index in range(5):
                await _title(db, name=f"Work {index}")
            with _answers((8.0, 50), []):
                report = await seed_ratings(db, budget=2, interval=0)

        assert report == {"checked": 2, "seeded": 2}
        async with sessions() as db:
            assert len(await _pending(db)) == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_restricted_titles_do_not_consume_rating_requests_or_budget():
    engine, sessions = await _factory()
    asked = []
    try:
        async with sessions() as db:
            restricted = await _title(
                db, name="Restricted", content_rating="suggestive"
            )
            public = await _title(db, name="Public", content_rating="mature")
            with _answers((8.0, 50), asked):
                report = await seed_ratings(db, budget=1, interval=0)

        assert report == {"checked": 1, "seeded": 1}
        assert asked == [RATED]
        async with sessions() as db:
            assert (await db.get(Title, restricted.id)).rating_seed_checked_at is None
            assert (await db.get(Title, public.id)).rating_seed_checked_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_tick_with_nothing_to_do_contacts_no_source():
    """An empty queue is the steady state, not the exception.

    Once the backfill is done this is what every tick looks like until the
    catalogue passes create a title. `process_next` answering None has to end
    the loop rather than count as a title, or the report would say the pass
    checked forty of nothing.
    """
    engine, sessions = await _factory()
    asked = []
    try:
        async with sessions() as db:
            with _answers((8.0, 50), asked):
                report = await seed_ratings(db, budget=40, interval=0)

        assert report == {"checked": 0, "seeded": 0}
        assert asked == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_one_paced_importer_serves_the_whole_tick():
    """Where the pacing lives, and why it has to be one instance.

    `_last_request_at` is on the importer. An instance per title remembers
    nothing, so the half-second between requests would silently become no
    interval at all and a tick would be forty requests as fast as the sources
    answer them.
    """
    engine, sessions = await _factory()
    created, real = [], rating_seed.RatingSeedImporter

    def spy(**kwargs):
        created.append(real(**kwargs))
        return created[-1]

    try:
        async with sessions() as db:
            for index in range(3):
                await _title(db, name=f"Work {index}")
            with _answers((8.0, 50), []), \
                 patch.object(rating_seed, "RatingSeedImporter", spy):
                report = await seed_ratings(db, budget=3, interval=0)

        assert report["checked"] == 3
        assert len(created) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_seed_becomes_the_starting_weight_of_the_public_rating():
    """Why any of this runs at all.

    The seed is not decoration beside the local score, it is the score until
    somebody votes: `rebuild_title_rating` weighs local votes against it and
    its count. A title that is never seeded reads 0.0 for ever.
    """
    engine, sessions = await _factory()
    try:
        async with sessions() as db:
            await _title(db, name="Rated")
            with _answers((8.0, 50), []):
                result = await RatingSeedImporter(interval=0).process_next(db)

        assert result["seeded"] is True
        assert result["source"] == "MangaPoisk"
        async with sessions() as db:
            title = await db.get(Title, result["title_id"])
            assert (title.rating_seed, title.rating_seed_count) == (8.0, 50)
            assert (title.rating, title.rating_count) == (8.0, 50)
    finally:
        await engine.dispose()
