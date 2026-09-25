"""The scheduled pass over every source's updates page."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.main as main


@asynccontextmanager
async def _held_lock(*_args, **_kwargs):
    yield True


@asynccontextmanager
async def _lock_held_elsewhere(*_args, **_kwargs):
    yield False


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


async def _run(walk, lock=_held_lock):
    with patch.object(main, "background_session", _Session), \
         patch.object(main, "walk_source_feeds", walk), \
         patch.object(main.redis_lock_manager, "lock", lock):
        await main.sync_source_feeds_job()


@pytest.mark.asyncio
async def test_the_pass_is_bounded_before_it_starts():
    walk = AsyncMock(return_value={"refreshed": 0, "filed": 0, "failed": 0, "sources_failed": []})
    await _run(walk)

    # A ceiling on the work one pass may create, not an expectation. Without
    # it a source that suddenly reports thousands of releases turns a
    # twenty-minute job into one that never finishes and never commits.
    assert walk.await_args.kwargs["pages_per_source"] == main.SOURCE_FEED_PAGES_PER_SOURCE
    assert walk.await_args.kwargs["max_refreshes_per_source"] == (
        main.SOURCE_FEED_REFRESHES_PER_SOURCE
    )


@pytest.mark.asyncio
async def test_a_second_process_does_not_walk_the_same_feeds():
    walk = AsyncMock()
    await _run(walk, lock=_lock_held_elsewhere)

    # Two web containers on one database would otherwise ask every source
    # twice and race to insert the same candidates.
    walk.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_pass_that_runs_out_of_time_leaves_a_usable_pool_behind():
    async def never_finishes(*_args, **_kwargs):
        raise TimeoutError

    engine = MagicMock(dispose=AsyncMock())
    with patch.object(main, "background_engine", engine):
        await _run(never_finishes)

    # Cancelling a long asyncpg operation can leave its pooled connection
    # unusable, and the next pass would then fail on pool_pre_ping rather than
    # on whatever was actually slow -- every twenty minutes, forever.
    engine.dispose.assert_awaited_once()

