"""The nightly refresh of non-MangaDex sources.

One pass walks every mapped source/title pair in a single sequential loop, so
whatever one pair costs, the pairs behind it wait for.
"""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.main as main


class _Session:
    def __init__(self, rows):
        self._rows = rows
        self.rollback = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    async def execute(self, _statement):
        return MagicMock(all=lambda: self._rows)


@asynccontextmanager
async def _held_lock(*_args, **_kwargs):
    yield True


async def _run_pass(rows, sync_title_chapters):
    service = MagicMock()
    service.sync_title_chapters = sync_title_chapters
    with patch.object(main, "background_session", lambda: _Session(rows)), \
         patch.object(main, "SyncService", MagicMock(return_value=service)), \
         patch.object(main.redis_lock_manager, "lock", _held_lock):
        await main.sync_extra_chapter_providers_job()
    return sync_title_chapters.await_args_list


@pytest.mark.asyncio
async def test_a_source_that_keeps_failing_is_dropped_for_the_rest_of_the_pass():
    """Otherwise a source that is simply down consumes the whole night.

    Every failure here is a request that ran to its timeout, so a few hundred
    mappings behind a dead source are a few hours in which the sources that do
    answer are never reached at all.
    """
    rows = [(title_id, "dead-source", None) for title_id in range(20)]
    rows += [(100, "live-source", None)]

    async def only_the_live_source_answers(_title_id, source_key):
        if source_key == "dead-source":
            raise RuntimeError("timed out")

    attempts = await _run_pass(rows, AsyncMock(side_effect=only_the_live_source_answers))

    tried = [call.args[1] for call in attempts]
    assert tried.count("dead-source") == main.FAILURES_BEFORE_DROPPING_SOURCE
    # The point of giving up: the source behind it still gets its turn.
    assert tried.count("live-source") == 1


@pytest.mark.asyncio
async def test_one_awkward_title_does_not_count_against_the_source():
    """Failures have to be consecutive; a success clears the tally."""
    rows = [(title_id, "flaky-source", None) for title_id in range(12)]
    outcomes = iter([RuntimeError("nope"), None] * 6)

    async def alternate(_title_id, _source_key):
        outcome = next(outcomes)
        if outcome is not None:
            raise outcome

    attempts = await _run_pass(rows, AsyncMock(side_effect=alternate))

    assert len(attempts) == len(rows)
