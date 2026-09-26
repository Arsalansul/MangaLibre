"""Two connection pools: one for readers, one for work nobody is waiting on.

The split matters as much as the sizes. Opening a title page queues two
background refreshes after the response (app/api/catalog.py), so a burst of
readers is also a burst of scraping. On one shared pool the two compete for the
same slots and the scraping, which holds a connection for as long as an
external site takes to answer, wins. `background_session` is deliberately the
smaller half: nobody is waiting on it.

Scripts under app/scripts run as their own process and so get their own pools
whichever factory they use; the distinction here is about the API process.

Why the numbers are set at all: SQLAlchemy's defaults are 5 connections plus 10
overflow with a 30-second wait, and that is a cliff rather than a slope. The
sixteenth concurrent query does not fail, it queues -- holding its request open
while more arrive behind it -- so response times stay flat until the queue
stops draining and everything times out together. See app/core/config.py.
"""
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from app.core.config import get_settings

settings = get_settings()


def _pool_options(size: int, overflow: int) -> dict:
    """Pool sizing for a real database, nothing for the SQLite used by tests.

    SQLite gets a pool class that accepts none of these arguments and raises on
    them, so the test suite cannot import this module if they are passed blind.
    """
    if settings.DATABASE_URL.startswith("sqlite"):
        return {}
    return {
        "pool_size": size,
        "max_overflow": overflow,
        "pool_timeout": settings.DB_POOL_TIMEOUT,
        "pool_recycle": settings.DB_POOL_RECYCLE,
        "pool_pre_ping": True,
    }


engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    **_pool_options(settings.DB_POOL_SIZE, settings.DB_MAX_OVERFLOW),
)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

background_engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    **_pool_options(
        settings.DB_BACKGROUND_POOL_SIZE, settings.DB_BACKGROUND_MAX_OVERFLOW
    ),
)
background_session = async_sessionmaker(
    background_engine, class_=AsyncSession, expire_on_commit=False
)


async def get_db() -> AsyncSession:
    async with async_session() as session:
        yield session


async def release_connection(db: AsyncSession) -> None:
    """Hand the pooled connection back before a slow call that is not the DB's.

    A session does not hold a connection because it is open; it holds one from
    its first query until the transaction ends, and checks another out on the
    next query. So a handler that reads a row and then waits on a bucket, or on
    somebody else's website, spends that entire wait occupying one of
    DB_POOL_SIZE slots while doing nothing with it. Enough of those at once and
    readers get DB_POOL_TIMEOUT rendered as a 500, which is the shape of the
    outage app/api/catalog.py's `get_source_release_pages` was rewritten for.

    A bare `await db.commit()` at such a point reads like a mistake, which is
    the whole reason this has a name.

    Only safe where nothing is pending: this commits, so a half-built row would
    be published rather than held. Where writes are already flushed the fix is
    to move them after the I/O instead -- see `upload_chapter`.

    `commit`, never `rollback`: rollback expires every object loaded so far, and
    the next attribute read would become a lazy load on an async session, which
    raises instead of waiting. That it does not expire depends on
    `expire_on_commit=False` above.
    """
    await db.commit()
