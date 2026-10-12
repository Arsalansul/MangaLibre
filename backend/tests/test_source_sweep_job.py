"""The five scheduled passes over titles that feeds do not cover."""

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


async def _run(job, sweep, *, available, lock=_held_lock):
    with patch.object(main, "background_session", _Session), \
         patch.object(main, "sweepable_source_keys", AsyncMock(return_value=available)), \
         patch.object(main, "sweep_sources", sweep), \
         patch.object(main.redis_lock_manager, "lock", lock):
        await job()


@pytest.mark.asyncio
@pytest.mark.parametrize(("job_name", "expected_keys", "expected_budget"), (
    ("sweep_mangabuff_chapters_job", ["mwx-mangabuff"], 30),
    ("sweep_mangapoisk_chapters_job", ["mwx-mangapoisk"], 30),
    ("sweep_remanga_chapters_job", ["mwx-remanga"], 20),
    ("sweep_other_source_chapters_job", ["mwx-mangahere", "nyora-mangafreak"], 2),
    ("sweep_mangadex_chapters_job", ["mangadex"], 20),
))
async def test_each_tick_owns_only_its_source_group(
    job_name, expected_keys, expected_budget,
):
    sweep = AsyncMock(return_value={
        "refreshed": 0, "failed": 0, "sources_dropped": [],
    })
    available = [
        "mangadex", "mwx-mangabuff", "mwx-mangapoisk",
        "mwx-remanga", "mwx-mangahere", "nyora-mangafreak",
    ]

    await _run(getattr(main, job_name), sweep, available=available)

    kwargs = sweep.await_args.kwargs
    assert kwargs["source_keys"] == expected_keys
    assert kwargs["budget_per_source"] == expected_budget
    assert kwargs["min_age"] == main.SWEEP_MIN_AGE
    assert kwargs["retry_after"] == main.SWEEP_RETRY_AFTER
    expected_interval = (
        main.SWEEP_MANGABUFF_MIN_SOURCE_INTERVAL_SECONDS
        if job_name == "sweep_mangabuff_chapters_job" else 0
    )
    assert kwargs["min_source_interval_seconds"] == expected_interval


@pytest.mark.asyncio
async def test_a_second_process_does_not_sweep_the_same_group():
    sweep = AsyncMock()
    await _run(
        main.sweep_mangabuff_chapters_job,
        sweep,
        available=["mwx-mangabuff"],
        lock=_lock_held_elsewhere,
    )
    sweep.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_tick_that_runs_out_of_time_leaves_a_usable_pool_behind():
    async def never_finishes(*_args, **_kwargs):
        raise TimeoutError

    engine = MagicMock(dispose=AsyncMock())
    with patch.object(main, "background_engine", engine):
        await _run(
            main.sweep_mangapoisk_chapters_job,
            never_finishes,
            available=["mwx-mangapoisk"],
        )
    engine.dispose.assert_awaited_once()


def test_each_group_fits_before_the_next_one_starts():
    """At a pessimistic two seconds per title every group stays below 5m."""
    other_source_count = 22
    budgets = (
        main.SWEEP_MANGABUFF_BUDGET,
        main.SWEEP_MANGAPOISK_BUDGET,
        main.SWEEP_REMANGA_BUDGET,
        other_source_count * main.SWEEP_BUDGET_PER_SOURCE,
        main.SWEEP_MANGADEX_BUDGET,
    )
    assert all(budget * 2 < main.SWEEP_JOB_TIMEOUT_SECONDS for budget in budgets)
    assert main.SWEEP_JOB_TIMEOUT_SECONDS < 5 * 60


def test_the_five_groups_are_spaced_five_minutes_apart():
    starts = (
        main.SWEEP_MANGABUFF_FIRST_RUN_MINUTES,
        main.SWEEP_MANGAPOISK_FIRST_RUN_MINUTES,
        main.SWEEP_REMANGA_FIRST_RUN_MINUTES,
        main.SWEEP_OTHER_FIRST_RUN_MINUTES,
        main.SWEEP_MANGADEX_FIRST_RUN_MINUTES,
    )
    assert all(later - earlier == 5 for earlier, later in zip(starts, starts[1:]))
    assert main.SWEEP_INTERVAL_MINUTES == 30
    assert main.SOURCE_FEED_INTERVAL_MINUTES == 20
