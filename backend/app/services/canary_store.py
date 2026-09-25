"""The canaries' memory: one reading per signal, kept across a restart.

Every canary asks a question whose answer means nothing on its own. Twelve
sources dropped out of the feed is either a catastrophe or Tuesday, depending
entirely on what the number was an hour ago -- and the process that knew is the
one that just restarted. So the readings live in the database, four rows of
them, next to everything else that has to outlive a container.

The module is deliberately two functions. A canary decides what is wrong; this
only remembers what it saw, and nothing here knows what any signal means.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import CanarySnapshot

logger = logging.getLogger(__name__)


async def read(db: AsyncSession, signal: str) -> CanarySnapshot | None:
    """The last reading for one signal, or None if there has never been one.

    Missing is not an error and never becomes one. The first pass after a
    deploy finds nothing here, and that is the ordinary case: a canary with no
    previous reading has nothing to compare against and must stay quiet rather
    than treat an empty table as a change.
    """
    return await db.scalar(
        select(CanarySnapshot).where(CanarySnapshot.signal == signal)
    )


async def write(db: AsyncSession, signal: str, *, observed: Any, streak: int) -> None:
    """Record what this pass saw. Does not commit -- the caller owns the unit.

    Read-then-write rather than a dialect UPSERT, and the reason is the tests:
    `ON CONFLICT` is spelled differently by PostgreSQL and SQLite, so the
    portable version would be two code paths of which the test suite exercises
    the one production does not run. There is no race to lose -- each signal is
    written by exactly one pass, and `max_instances=1` means no two runs of
    that pass overlap.
    """
    snapshot = await read(db, signal)
    if snapshot is None:
        db.add(CanarySnapshot(signal=signal, observed=observed, streak=streak))
        return
    snapshot.observed = observed
    snapshot.streak = streak
    # Written by hand rather than left to `onupdate`, which only fires when
    # something else changed. A canary reporting the same reading over and over
    # is the normal case, and its row must still say that it was looked at --
    # a stale timestamp there reads as a canary that stopped running.
    snapshot.observed_at = func.now()
