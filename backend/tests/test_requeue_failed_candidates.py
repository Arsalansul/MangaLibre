"""The one-off that hands candidates back once the defect that failed them is gone.

The enrichment pass never revisits `failed`, so a repair on our side reaches
nothing already parked there. These pin the two things that make the script
safe to run on a live queue: it touches only what both filters name, and a row
it moves is genuinely fresh -- `attempts` back to zero, so the next transient
error does not park it again on the first try.
"""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, MwxCatalogCandidate
from app.scripts.requeue_failed_candidates import requeue


async def a_database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def a_candidate(source_key, title, *, state="failed", error=None, attempts=3):
    return MwxCatalogCandidate(
        source_key=source_key,
        source_title_id=f"/Manga/{title}",
        catalog_title=title,
        state=state,
        attempts=attempts,
        error=error,
    )


UNNAMED = "nyora-mangafreak не описывает тайтл /Manga/Beshari_Gurashi"
GREENLET = "greenlet_spawn has not been called; can't call await_only()"


async def a_queue(db):
    db.add_all([
        a_candidate("nyora-mangafreak", "Beshari_Gurashi", error=UNNAMED),
        a_candidate("nyora-mangafreak", "Blue_Lock", error=UNNAMED),
        # Same source family, a different defect: ours too, and not repaired.
        a_candidate("nyora-asurascans", "Solo_Leveling", error=GREENLET),
        # The same text from a source outside the prefix.
        a_candidate("mwx-mangapoisk", "Kaiju", error=UNNAMED),
        # Already waiting its turn; the script must not reset its attempts.
        a_candidate("nyora-mangafreak", "Berserk", state="retry", attempts=2,
                    error=UNNAMED),
    ])
    await db.commit()


@pytest.mark.asyncio
async def test_only_the_rows_both_filters_name_are_handed_back():
    sessions = await a_database()
    async with sessions() as db:
        await a_queue(db)

        moved = await requeue(db, source_prefix="nyora-",
                              error_contains="не описывает тайтл")

        assert moved == {"nyora-mangafreak": 2}
        states = {row.catalog_title: (row.state, row.attempts, row.error)
                  for row in (await db.execute(select(MwxCatalogCandidate))).scalars()}
    assert states["Beshari_Gurashi"] == ("pending", 0, None)
    assert states["Blue_Lock"] == ("pending", 0, None)
    # A different defect under the same prefix is untouched: the error text is
    # the only evidence that the repair applies, and it does not apply here.
    assert states["Solo_Leveling"] == ("failed", 3, GREENLET)
    assert states["Kaiju"] == ("failed", 3, UNNAMED)
    # Not `failed`, so not ours to reset -- it still has one attempt of its own
    # left and is already in the pass's selection.
    assert states["Berserk"] == ("retry", 2, UNNAMED)


@pytest.mark.asyncio
async def test_a_dry_run_reports_the_same_rows_and_writes_none_of_them():
    sessions = await a_database()
    async with sessions() as db:
        await a_queue(db)

        preview = await requeue(db, source_prefix="nyora-",
                                error_contains="не описывает тайтл", dry_run=True)
        assert preview == {"nyora-mangafreak": 2}

        # Read on a new session, because a rollback leaves the rows in this one
        # expired rather than restored and could agree with itself.
    async with sessions() as db:
        rows = (await db.execute(select(MwxCatalogCandidate).where(
            MwxCatalogCandidate.state == "failed"))).scalars().all()
    assert len(rows) == 4
    assert all(row.attempts == 3 for row in rows)


@pytest.mark.asyncio
async def test_running_it_twice_is_running_it_once():
    sessions = await a_database()
    async with sessions() as db:
        await a_queue(db)
        await requeue(db, source_prefix="nyora-", error_contains="не описывает тайтл")

        # The second run finds nothing: the rows it moved no longer carry the
        # error it selects on, so a rerun cannot reset the attempts of a
        # candidate that has since failed again for a new reason.
        again = await requeue(db, source_prefix="nyora-",
                              error_contains="не описывает тайтл")
    assert again == {}


@pytest.mark.asyncio
async def test_a_limit_takes_the_oldest_rows_and_leaves_the_rest_queued():
    sessions = await a_database()
    async with sessions() as db:
        await a_queue(db)

        moved = await requeue(db, source_prefix="nyora-",
                              error_contains="не описывает тайтл", limit=1)
        assert moved == {"nyora-mangafreak": 1}
        pending = (await db.execute(select(MwxCatalogCandidate).where(
            MwxCatalogCandidate.state == "pending"))).scalars().all()
    # Oldest first, so a queue too large for one sitting drains in order
    # instead of re-offering the same arbitrary slice on every run.
    assert [row.catalog_title for row in pending] == ["Beshari_Gurashi"]
