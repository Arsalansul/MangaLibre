"""The scheduled pass that keeps the matching index level with the names."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.main as main


class _Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


async def _run(reconcile):
    with patch.object(main, "background_session", _Session), \
         patch.object(main, "reconcile_name_keys", reconcile):
        await main.drain_name_keys_job()


@pytest.mark.asyncio
async def test_the_drain_is_bounded_before_it_starts():
    reconcile = AsyncMock(return_value=0)
    await _run(reconcile)

    kwargs = reconcile.await_args.kwargs
    assert kwargs["budget"] == main.NAME_KEY_DRAIN_BUDGET
    # No `full`: the automatic choice is what makes the first tick after a
    # `NAME_KEY_VERSION` bump rebuild the table, and forcing either value here
    # would take that decision away from the place that can see the table.
    assert "full" not in kwargs


@pytest.mark.asyncio
async def test_a_drain_that_runs_out_of_time_leaves_a_usable_pool_behind():
    """Cancelling a long asyncpg statement can poison its pooled connection.

    More likely here than in any job beside it: a rebuild is the longest purely
    database-bound operation in the system, and the deadline exists for exactly
    that case.
    """
    reconcile = AsyncMock(side_effect=TimeoutError)
    engine = MagicMock(dispose=AsyncMock())
    with patch.object(main, "background_engine", engine):
        await _run(reconcile)

    engine.dispose.assert_awaited_once()


def test_the_drain_keeps_ahead_of_the_pass_that_reads_the_keys():
    """The arithmetic the constants have to satisfy, written down.

    `matching_titles` is the only consumer of the stored keys and
    `enrich_mwx_metadata` is its only caller, so draining less often than that
    pass runs would guarantee it matched against keys older than one of its own
    passes. Starting in the same minute would be worse than useless: both take
    the same advisory lock, and the loser does not wait -- it gives up the tick.
    """
    assert main.NAME_KEY_DRAIN_INTERVAL_MINUTES <= main.MWX_CATALOG_METADATA_INTERVAL_MINUTES
    assert main.NAME_KEY_DRAIN_FIRST_RUN_MINUTES != main.MWX_CATALOG_METADATA_FIRST_RUN_MINUTES
