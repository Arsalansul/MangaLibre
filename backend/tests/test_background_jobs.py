"""What this deployment does when nobody is looking at it.

The five recurring passes are the whole of the automatic side of the site --
catalogue discovery, metadata enrichment, the feed walk, the name-key drain and
the chapter sweep -- and until this file they were asserted by nothing at all.
They were registered inside `lifespan`, which no test enters, so a job that
silently stopped being scheduled, or that came back at the wrong interval,
would have been discovered by a reader noticing that chapters had stopped
arriving.

A stub scheduler rather than a real `AsyncIOScheduler`: the subject is which
jobs are registered and when they first run, and a real scheduler would need a
running event loop to say the same thing.
"""

from datetime import datetime, timedelta, timezone

from app import main


class _Scheduler:
    """Records `add_job` and nothing else."""

    def __init__(self):
        self.jobs = []

    def add_job(self, func, trigger, *, id, minutes, next_run_time):
        self.jobs.append({
            "func": func, "trigger": trigger, "id": id,
            "minutes": minutes, "next_run_time": next_run_time,
        })


def _registered(now=None):
    scheduler = _Scheduler()
    main.register_background_jobs(scheduler, now=now)
    return {job["id"]: job for job in scheduler.jobs}


def test_every_recurring_pass_is_registered():
    jobs = _registered()
    assert set(jobs) == {
        "mwx_catalog_sync",
        "mwx_catalog_metadata_sync",
        "source_feed_sync",
        "name_key_drain",
        "source_chapter_sweep",
    }
    assert all(job["trigger"] == "interval" for job in jobs.values())


def test_each_pass_repeats_at_its_own_interval():
    jobs = _registered()
    assert jobs["mwx_catalog_sync"]["minutes"] == main.MWX_CATALOG_INTERVAL_MINUTES
    assert (jobs["mwx_catalog_metadata_sync"]["minutes"]
            == main.MWX_CATALOG_METADATA_INTERVAL_MINUTES)
    assert jobs["source_feed_sync"]["minutes"] == main.SOURCE_FEED_INTERVAL_MINUTES
    assert jobs["name_key_drain"]["minutes"] == main.NAME_KEY_DRAIN_INTERVAL_MINUTES
    assert jobs["source_chapter_sweep"]["minutes"] == main.SWEEP_INTERVAL_MINUTES


def test_each_pass_calls_the_job_it_is_named_after():
    jobs = _registered()
    assert jobs["mwx_catalog_sync"]["func"] is main.sync_mwx_catalog_job
    assert jobs["mwx_catalog_metadata_sync"]["func"] is main.sync_mwx_catalog_metadata_job
    assert jobs["source_feed_sync"]["func"] is main.sync_source_feeds_job
    assert jobs["name_key_drain"]["func"] is main.drain_name_keys_job
    assert jobs["source_chapter_sweep"]["func"] is main.sweep_source_chapters_job


def test_no_two_passes_start_at_the_same_moment():
    """The stagger is the point of the first-run offsets.

    Five passes firing together on a cold start would put every source's
    politeness budget, the database pool and the blocking thread pool under all
    five at once, in the same minute the process is also serving its first
    readers.
    """
    starts = [job["next_run_time"] for job in _registered().values()]
    assert len(set(starts)) == len(starts)


def test_the_sweep_starts_half_an_interval_behind_the_feed():
    """Both run every 20 minutes and both refresh chapters.

    Started together they would stay together for the life of the process,
    which is the one arrangement that guarantees the two chapter passes always
    compete. Half an interval apart they interleave instead.
    """
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    jobs = _registered(now=now)
    feed = jobs["source_feed_sync"]["next_run_time"]
    sweep = jobs["source_chapter_sweep"]["next_run_time"]
    assert sweep - feed == timedelta(minutes=main.SOURCE_FEED_INTERVAL_MINUTES // 2)


def test_the_first_runs_are_measured_from_one_instant():
    """Offsets from a single `now`, not from five separate clock reads.

    Five `datetime.now()` calls drift by however long the registration takes,
    which is why this function takes the instant as an argument.
    """
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    jobs = _registered(now=now)
    assert jobs["mwx_catalog_metadata_sync"]["next_run_time"] == now + timedelta(
        minutes=main.MWX_CATALOG_METADATA_FIRST_RUN_MINUTES
    )
    assert jobs["source_feed_sync"]["next_run_time"] == now + timedelta(
        minutes=main.SOURCE_FEED_FIRST_RUN_MINUTES
    )
    assert jobs["name_key_drain"]["next_run_time"] == now + timedelta(
        minutes=main.NAME_KEY_DRAIN_FIRST_RUN_MINUTES
    )
    assert jobs["source_chapter_sweep"]["next_run_time"] == now + timedelta(
        minutes=main.SWEEP_FIRST_RUN_MINUTES
    )


def test_no_pass_fires_the_moment_the_process_comes_up():
    """A cold start is the worst moment for a network pass.

    The caches are empty, the connection pools are cold and a deploy may be
    restarting the container repeatedly; a job at +0 would run a full pass on
    every one of those restarts.
    """
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert all(job["next_run_time"] > now for job in _registered(now=now).values())


def test_the_httpx_logger_stays_above_info_because_its_lines_carry_the_bot_token():
    """Pinned for tidiness once; load-bearing for a secret now.

    httpx logs the whole request line at INFO, and the Telegram bot carries its
    token in the path, so an unpinned httpx writes `POST /bot<token>/sendMessage`
    on every send. The docstring of `configure_logging` explains the pin by
    noise, and noise is a reason somebody eventually decides to accept -- this
    is what makes that decision fail loudly instead.
    """
    import logging

    main.configure_logging()
    assert logging.getLogger("httpx").level > logging.INFO
