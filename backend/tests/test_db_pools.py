"""The connection pools, and the one number that makes their limit visible.

These are cheap assertions about configuration rather than about behaviour,
which is the point: the failure they guard is silent. A pool that queues
instead of refusing gives no signal at all until the queue stops draining.
"""
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.database import session as db_session
from app.main import _pool_usage, health


def test_background_work_does_not_share_the_readers_pool():
    """Opening a title page queues two refreshes, so readers and scraping burst
    together. On one pool the scraping, which waits on an external site for
    every connection it holds, took the slots the readers were waiting for.
    """
    assert db_session.engine is not db_session.background_engine


def test_the_background_pool_is_the_smaller_half():
    settings = db_session.settings
    assert settings.DB_BACKGROUND_POOL_SIZE < settings.DB_POOL_SIZE


def test_a_background_pool_that_outgrew_the_readers_is_refused():
    """Inverted, the split still exists and does the opposite of its job."""
    with pytest.raises(ValidationError):
        Settings(DB_POOL_SIZE=5, DB_BACKGROUND_POOL_SIZE=20)


def test_the_readers_pool_is_no_longer_sqlalchemys_default_fifteen():
    """15 of the 100 connections Postgres offers, and a 30-second queue behind
    them, was a default nobody had chosen.
    """
    settings = db_session.settings
    assert settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW > 15
    assert settings.DB_POOL_TIMEOUT < 30


def test_sqlite_is_given_no_pool_arguments():
    """The test database is SQLite, whose pool raises on every one of them."""
    assert db_session._pool_options(20, 10) == {}


def test_a_pool_that_counts_nothing_is_reported_as_unpooled_rather_than_zero():
    """Zeroes would read as an idle pool, which is a worse lie than "unknown"."""
    assert _pool_usage(db_session.engine, 30) == {"pooled": False}


@pytest.mark.asyncio
async def test_health_reports_how_close_each_pool_is_to_its_ceiling():
    """The only early warning this failure gives, and nothing was watching it."""
    body = await health()

    assert body["status"] == "ok"
    assert set(body["db_pools"]) == {"requests", "background"}
