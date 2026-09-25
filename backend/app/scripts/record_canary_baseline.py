"""Accept the current level of retired chapters as the one we live with.

    docker compose exec -T backend python -m app.scripts.record_canary_baseline
    docker compose exec -T backend python -m app.scripts.record_canary_baseline --write

**This is a convenience, not an arming step.** The orphan canary arms itself:
a source key it has never seen is adopted in silence on its first pass, a
count that falls is adopted at once, and a rise nobody explains is adopted
after `ORPHAN_ADOPT_AFTER_PASSES` with a WARNING. Forgetting to run this
leaves nothing blind. Running it at the wrong moment does real damage, which
is the asymmetry the defaults below are shaped around.

The one use that is genuinely load-bearing: an operator who *knows* a rise was
deliberate -- an admin unpublished local releases through the team tools, which
`canaries.py` already names as a human decision this canary will call a fault
-- accepting that level now instead of eating two hours of alerts for it.
Secondarily: seeding a fresh deployment or a restored dump at a chosen moment
rather than at whatever moment the scheduler picks.

**The harmful moment, named.** Run this after a rollout that destroyed
chapters and the damage becomes the accepted level, permanently and silently:
the canary compares against what it finds here and never mentions those
chapters again. Three things stand in the way, and all three are deliberate:
writing is not the default, a raise needs `--accept-higher` on top of that,
and the runbook says to run this against the image you are *replacing*, never
the one you are validating.

Only one signal in this system has a baseline a human can record.
`releases.orphaned` holds `observed["baselines"]`, a level per source key, and
that is it. The other five are listed here so that nobody has to re-derive why
they are absent:

  * `pass.*`             -- `observed["last_success_at"]` is what the
                            heartbeat judges the deployment by. Writing it
                            would tell the dead-man's switch that a pass which
                            has not run did run. This script must never touch
                            these rows, and there is a test that says so.
  * `releases.orphaned.slow` -- holds a reading, not a baseline; the threshold
                            is `ORPHAN_QUERY_SLOW_SECONDS`, a constant.
  * `process.rss`        -- the floor lives in module globals and is meant to
                            die with the process. Read it in the log.
  * `process.started`    -- a restart counter. Nothing to accept.
  * `job.<id>.*`         -- no row at all; the cooldown is in memory.

**Preview is the default and `--write` is the opt-in**, which inverts what
`requeue_failed_candidates.py` does. That script's two required filters are
its safety and its damage is visible in the next pass. Here there are no
filters, the write is one row, and the damage is a canary that stays quiet
about something it should have reported -- invisible precisely when it
matters. So the safe direction is the one you get by typing less.
"""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import async_session
from app.services import canaries, canary_store
from app.services.redis_lock import redis_lock_manager


class Refused(RuntimeError):
    """The measurement is above what is stored and nobody said to accept it."""


async def plan_baseline(
    db: AsyncSession,
    *,
    accept_higher: bool = False,
) -> dict:
    """Measure, compare against the stored row, and say what would be written.

    Writes nothing. The caller decides, so that the same comparison backs both
    the preview and the write and they cannot drift apart.
    """
    cutoff = canaries._now() - canaries.ORPHAN_SETTLE
    measured = await canaries.measure_orphans(db, cutoff)
    settled = {key: counts["settled"] for key, counts in measured.items()}
    young = {key: counts["young"] for key, counts in measured.items()}

    previous = await canary_store.read(db, canaries.ORPHAN_SIGNAL)
    remembered = previous.observed if previous is not None else None
    stored = dict((remembered or {}).get("baselines") or {})
    streaks = dict((remembered or {}).get("streaks") or {})

    # A source with nothing retired returns no row from the query at all, and
    # dropping it here would re-invent the rise-from-nothing that
    # `_judge_orphans` goes out of its way to prevent. Pruning is a non-goal:
    # a key that has ever been counted keeps its place at zero.
    for key in stored:
        settled.setdefault(key, 0)

    raised = sorted(
        key for key, count in settled.items()
        if key in stored and count > stored[key]
    )
    if raised and not accept_higher:
        raise Refused(
            "these sources are above their accepted level: "
            + ", ".join(f"{key} {stored[key]} -> {settled[key]}" for key in raised)
        )

    return {
        "cutoff": cutoff,
        "stored": stored,
        "settled": settled,
        "young": young,
        "raised": raised,
        # Every source's run ends here: a human has accepted this level, so the
        # streak stops now rather than two hours from now.
        "streaks": {key: 0 for key in settled},
        "had_row": previous is not None,
        "measured_at": remembered.get("measured_at") if remembered else None,
    }


async def record_baseline(db: AsyncSession, plan: dict) -> None:
    """Write the planned level. The caller commits.

    Everything the row carried is rebuilt, not just `baselines`: the daily
    digest reads `observed["settled"]`, and a partial dict would make it say
    "none" until the next pass repaired it.
    """
    await canary_store.write(
        db,
        canaries.ORPHAN_SIGNAL,
        observed={
            "baselines": dict(plan["settled"]),
            "streaks": dict(plan["streaks"]),
            "settled": dict(plan["settled"]),
            "young": dict(plan["young"]),
            "measured_at": canaries._now().isoformat(),
        },
        streak=0,
    )


def _report(plan: dict, *, write: bool) -> None:
    print(f"Chapters retired before {plan['cutoff'].isoformat()} and not replaced.")
    if not plan["had_row"]:
        print("This canary has never run against this database -- there is no")
        print("stored level to compare with, so everything below is new.")
    elif plan["measured_at"]:
        print(f"The stored row was last written by a pass at {plan['measured_at']}.")

    if not plan["settled"]:
        print("No source has a retired chapter without a replacement. Nothing to record.")
        return

    print()
    print(f"  {'source':<28} {'stored':>8} {'measured':>9} {'young':>7}")
    for key in sorted(plan["settled"]):
        was = plan["stored"].get(key)
        print(
            f"  {key:<28} {'-' if was is None else was:>8} "
            f"{plan['settled'][key]:>9} {plan['young'].get(key, 0):>7}"
        )

    if plan["raised"]:
        print()
        print("Accepting a HIGHER level for: " + ", ".join(plan["raised"]))
        print("Those chapters will never be mentioned by this canary again.")

    print()
    if write:
        print("Recorded. Every streak is cleared.")
    else:
        print("Nothing was written. Add --write to record this level.")


async def run(*, write: bool, accept_higher: bool) -> int:
    # The same lock the scheduled check takes, by the same name. `canary_store`
    # reads-then-writes and rests on there being exactly one writer per signal;
    # this script is the first second writer that has ever existed, and the
    # moment it is most likely to be run -- just after a deploy -- is a moment
    # the job also fires. The lock is fail-open when Redis is unreachable, so
    # this is hygiene rather than a guarantee.
    try:
        async with redis_lock_manager.lock("orphaned-release-check", ttl=300) as acquired:
            if not acquired:
                print("The orphan check is running right now. Try again in a moment.")
                return 1
            async with async_session() as db:
                try:
                    plan = await plan_baseline(db, accept_higher=accept_higher)
                except Refused as refusal:
                    print(f"Refused: {refusal}")
                    print()
                    print("If that rise is something you did on purpose, say so with")
                    print("--accept-higher. If it is not, do not record it: look at the")
                    print("chapters first, with")
                    print("  docker compose logs backend | grep 'retired with no replacement'")
                    return 2
                if write:
                    await record_baseline(db, plan)
                    await db.commit()
    finally:
        # Left open, the connection is closed by its `__del__` after
        # `asyncio.run` has already torn the loop down, and the last thing this
        # script prints is then a RuntimeError traceback. Nothing has gone
        # wrong, but nobody reading it at three in the morning knows that.
        await redis_lock_manager.close()
    _report(plan, write=write)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true",
                        help="record the measured level (without this, only report it)")
    parser.add_argument("--accept-higher", action="store_true",
                        help="allow accepting a level ABOVE the stored one")
    options = parser.parse_args()
    raise SystemExit(asyncio.run(
        run(write=options.write, accept_higher=options.accept_higher)
    ))
