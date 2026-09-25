"""The scheduled pass over the titles no feed mentions."""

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


async def _run(sweep, lock=_held_lock):
    with patch.object(main, "background_session", _Session), \
         patch.object(main, "sweep_sources", sweep), \
         patch.object(main.redis_lock_manager, "lock", lock):
        await main.sweep_source_chapters_job()


@pytest.mark.asyncio
async def test_the_tick_is_bounded_per_source_before_it_starts():
    sweep = AsyncMock(return_value={"refreshed": 0, "failed": 0, "sources_dropped": []})
    await _run(sweep)

    kwargs = sweep.await_args.kwargs
    assert kwargs["budget_per_source"] == main.SWEEP_BUDGET_PER_SOURCE
    assert kwargs["budget_overrides"] == main.SWEEP_BUDGET_OVERRIDES
    assert kwargs["min_age"] == main.SWEEP_MIN_AGE
    assert kwargs["retry_after"] == main.SWEEP_RETRY_AFTER
    # No source_keys: the job sweeps whatever the database has mappings for,
    # so a source added later needs no change here.
    assert "source_keys" not in kwargs


@pytest.mark.asyncio
async def test_a_second_process_does_not_sweep_the_same_mappings():
    sweep = AsyncMock()
    await _run(sweep, lock=_lock_held_elsewhere)

    # Two web containers on one database would otherwise ask every source
    # twice per tick, doubling the traffic we are being careful about.
    sweep.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_tick_that_runs_out_of_time_leaves_a_usable_pool_behind():
    async def never_finishes(*_args, **_kwargs):
        raise TimeoutError

    engine = MagicMock(dispose=AsyncMock())
    with patch.object(main, "background_engine", engine):
        await _run(never_finishes)

    engine.dispose.assert_awaited_once()


def test_the_tick_fits_inside_its_own_deadline():
    """The arithmetic that makes the constants above safe, written down.

    Measured on the live catalogue at 1.0s a title for mangabuff and 1.4s for
    mangapoisk. At two seconds a title -- pessimistic, and what a slow day
    looks like -- the whole tick must still finish well inside the timeout,
    because a tick cut off by the deadline drops the sources at the tail of
    the wave order every single time.
    """
    sources = 25  # what the development catalogue holds today
    budget = sum(main.SWEEP_BUDGET_OVERRIDES.values()) + (
        sources - len(main.SWEEP_BUDGET_OVERRIDES)
    ) * main.SWEEP_BUDGET_PER_SOURCE
    assert budget * 2 < main.SWEEP_JOB_TIMEOUT_SECONDS / 2


def test_the_sweep_runs_half_an_interval_after_the_feed():
    """Both ask the same sites on the same interval, so they alternate.

    Same interval and the same first run would have them asking one site
    together every twenty minutes forever -- two passes' worth of traffic in
    one burst, and nineteen quiet minutes either side of it.
    """
    assert main.SWEEP_INTERVAL_MINUTES == main.SOURCE_FEED_INTERVAL_MINUTES
    gap = main.SWEEP_FIRST_RUN_MINUTES - main.SOURCE_FEED_FIRST_RUN_MINUTES
    assert gap == main.SOURCE_FEED_INTERVAL_MINUTES // 2
