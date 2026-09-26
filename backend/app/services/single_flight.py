"""One call per key in flight, shared by everyone who asks for it.

Two callers with the same key are asking the same question of the same source,
so the second one joins the first instead of repeating it. The wait is shielded
and the work is not: a caller who gives up leaves the call running, which is
the point -- the call is usually already costing a thread or a socket that
giving up would not have stopped, and its answer is worth more stored than
thrown away.

The key is the cache key the answer will be written under. One rule, and it
makes the key self-describing in a log without a second name to pass in.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Dict, Generic, TypeVar

logger = logging.getLogger(__name__)

V = TypeVar("V")


class SingleFlight(Generic[V]):
    """Hold this on an instance, never at module or class scope.

    A task belongs to the loop that created it, and a shared dict would hand
    one test's task to the next test's loop.
    """

    def __init__(self) -> None:
        self._inflight: Dict[str, "asyncio.Task[V]"] = {}

    def __len__(self) -> int:
        """So a test can say nothing was left behind without reaching in."""
        return len(self._inflight)

    async def run(self, key: str, factory: Callable[[], Awaitable[V]]) -> V:
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(factory())
            # Both registered before the first await, so there is no window in
            # which the task is finished and nothing removes its entry.
            self._inflight[key] = task
            task.add_done_callback(self._finished(key))
        # Shielded rather than awaited directly: awaiting a task hands the
        # waiter's cancellation to it, so one caller giving up would cancel the
        # work every other caller is waiting on. The same separation
        # `run_blocking` makes for a thread it cannot stop.
        return await asyncio.shield(task)

    def _finished(self, key: str) -> Callable[["asyncio.Task[V]"], None]:
        """Drop the entry, so nothing in this dict outlives its own call."""

        def finished(task: "asyncio.Task[V]") -> None:
            if self._inflight.get(key) is task:
                del self._inflight[key]
            if not task.cancelled() and task.exception() is not None:
                # Retrieved here as well as by the waiters, so a failure whose
                # waiters had all left is never reported by the loop as an
                # error with no request behind it.
                logger.debug("Shared call for %s failed: %r", key, task.exception())

        return finished
