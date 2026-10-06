"""The scheduled pass that seeds a new title's rating from its sources.

The queue has always existed -- a Title is born with `rating_seed_checked_at`
NULL and a partial index points at it -- but nothing drained it except a
script run by hand. These cases are about the pass that does, and about the
one thing it shares with an operator: the sources themselves.
"""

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


async def _run(seed, lock=_held_lock, record=None):
    with patch.object(main, "background_session", _Session), \
         patch.object(main, "seed_ratings", seed), \
         patch.object(main.canaries, "record_pass", record or AsyncMock()), \
         patch.object(main.redis_lock_manager, "lock", lock):
        await main.seed_title_ratings_job()


@pytest.mark.asyncio
async def test_the_tick_is_bounded_before_it_asks_any_source():
    seed = AsyncMock(return_value={"checked": 0, "seeded": 0})
    await _run(seed)

    assert seed.await_args.kwargs["budget"] == main.RATING_SEED_BUDGET


@pytest.mark.asyncio
async def test_a_backfill_running_by_hand_stands_the_scheduled_pass_down():
    """The lock's only real contender, and the reason it is here at all.

    `process_next` selects `FOR UPDATE SKIP LOCKED`, so the two could never
    work the same title. What they would double is the request rate at every
    source, which is the thing this deployment is careful about everywhere.
    """
    seed = AsyncMock()
    await _run(seed, lock=_lock_held_elsewhere)

    seed.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_tick_that_stood_aside_still_reports_that_it_ran():
    """The one place this pass departs from the four jobs above it.

    A backfill holds that lock for the better part of a day. The other jobs
    return in silence when they lose theirs, because whoever holds it is
    another container recording the pass itself -- here it is a person, and
    `PASS_MAX_SILENCE` would withhold the heartbeat forty-five minutes into
    work that person started.
    """
    record = AsyncMock()
    await _run(AsyncMock(), lock=_lock_held_elsewhere, record=record)

    assert record.await_args.args[1] == "rating_seed_import"


@pytest.mark.asyncio
async def test_a_tick_that_runs_out_of_time_leaves_a_usable_pool_behind():
    async def never_finishes(*_args, **_kwargs):
        raise TimeoutError

    engine = MagicMock(dispose=AsyncMock())
    with patch.object(main, "background_engine", engine):
        await _run(never_finishes)

    engine.dispose.assert_awaited_once()


def test_the_tick_fits_inside_its_own_deadline():
    """Two numbers that have to move together, and one that bounds both.

    Two seconds a title is the pessimistic figure the sweep's own arithmetic
    uses, measured against a heavier fetch on the same sites. The second
    assertion is the one that is easy to lose: under `max_instances=1` a tick
    still running when the next is due is not queued behind it, it is dropped.
    """
    assert main.RATING_SEED_BUDGET * 2 < main.RATING_SEED_JOB_TIMEOUT_SECONDS / 2
    assert (main.RATING_SEED_JOB_TIMEOUT_SECONDS * 2
            <= main.RATING_SEED_INTERVAL_MINUTES * 60)


def test_the_rating_pass_never_shares_a_minute_with_a_pass_that_asks_sources():
    """The offsets, checked against the four passes that also fetch.

    The metadata pass, the drain, the feed and the sweep are placed where they
    are for their own reasons; this one has to fit between them without landing
    on one, because a minute shared is two passes queueing on the same two html
    slots at the same source.

    Not checked here: the memory check at :4 every fifteen minutes, which this
    does share a minute with at :19 and :49. That collision is deliberate --
    no ten-minute offset can dodge all three fifteen-minute passes -- and the
    memory check is the one that costs nothing to land on, because it takes no
    lock and opens no session.

    An hour is enough to see every coincidence: every interval here divides
    sixty.
    """
    def minutes(first, interval):
        return {(first + step * interval) % 60 for step in range(60 // interval)}

    ours = minutes(main.RATING_SEED_FIRST_RUN_MINUTES,
                   main.RATING_SEED_INTERVAL_MINUTES)
    for first, interval in (
        (main.MWX_CATALOG_METADATA_FIRST_RUN_MINUTES,
         main.MWX_CATALOG_METADATA_INTERVAL_MINUTES),
        (main.NAME_KEY_DRAIN_FIRST_RUN_MINUTES,
         main.NAME_KEY_DRAIN_INTERVAL_MINUTES),
        (main.SOURCE_FEED_FIRST_RUN_MINUTES, main.SOURCE_FEED_INTERVAL_MINUTES),
        (main.SWEEP_MANGABUFF_FIRST_RUN_MINUTES, main.SWEEP_INTERVAL_MINUTES),
        (main.SWEEP_MANGAPOISK_FIRST_RUN_MINUTES, main.SWEEP_INTERVAL_MINUTES),
        (main.SWEEP_OTHER_FIRST_RUN_MINUTES, main.SWEEP_INTERVAL_MINUTES),
        (main.SWEEP_MANGADEX_FIRST_RUN_MINUTES, main.SWEEP_INTERVAL_MINUTES),
    ):
        assert not ours & minutes(first, interval)
