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

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from apscheduler import events

from app import main


class _Scheduler:
    """Records `add_job` and `add_listener`, and nothing else."""

    def __init__(self):
        self.jobs = []
        self.listeners = []

    def add_job(self, func, trigger, *, id, minutes, next_run_time):
        self.jobs.append({
            "func": func, "trigger": trigger, "id": id,
            "minutes": minutes, "next_run_time": next_run_time,
        })

    def add_listener(self, callback, mask):
        self.listeners.append((callback, mask))


class _Event:
    """One APScheduler job event, as the scheduler hands it to a listener."""

    def __init__(self, code, job_id, exception=None):
        self.code = code
        self.job_id = job_id
        self.exception = exception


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
        "orphaned_release_check",
        "process_memory_check",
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
    assert (jobs["orphaned_release_check"]["minutes"]
            == main.ORPHAN_CHECK_INTERVAL_MINUTES)
    assert (jobs["process_memory_check"]["minutes"]
            == main.MEMORY_CHECK_INTERVAL_MINUTES)


def test_each_pass_calls_the_job_it_is_named_after():
    jobs = _registered()
    assert jobs["mwx_catalog_sync"]["func"] is main.sync_mwx_catalog_job
    assert jobs["mwx_catalog_metadata_sync"]["func"] is main.sync_mwx_catalog_metadata_job
    assert jobs["source_feed_sync"]["func"] is main.sync_source_feeds_job
    assert jobs["name_key_drain"]["func"] is main.drain_name_keys_job
    assert jobs["source_chapter_sweep"]["func"] is main.sweep_source_chapters_job
    assert (jobs["orphaned_release_check"]["func"]
            is main.check_orphaned_releases_job)
    assert jobs["process_memory_check"]["func"] is main.check_process_memory_job


def test_no_two_passes_start_at_the_same_moment():
    """The stagger is the point of the first-run offsets.

    Every job firing together on a cold start would put every source's
    politeness budget, the database pool and the blocking thread pool under all
    of them at once, in the same minute the process is also serving its first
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


# --- Being told when a pass stops working ---


def test_the_scheduler_is_watched_for_all_three_ways_a_pass_can_fail():
    """Each of the three is silent on its own, and means something different.

    A job that raised has a traceback in the log and nothing else; a missed run
    means the loop was blocked past the grace time; and a skipped run means the
    previous pass is still going, which under `max_instances=1` is invisible
    everywhere -- the process is up, the log is quiet, the work is not being
    done at the rate it is supposed to be.
    """
    scheduler = _Scheduler()
    main.register_background_jobs(scheduler, now=datetime(2026, 1, 1, tzinfo=timezone.utc))

    assert len(scheduler.listeners) == 1
    callback, mask = scheduler.listeners[0]
    assert callback is main.report_job_trouble
    for code in (events.EVENT_JOB_ERROR, events.EVENT_JOB_MISSED,
                 events.EVENT_JOB_MAX_INSTANCES):
        assert mask & code, code
    # Nothing else: a listener woken by every successful run would send one
    # alert every five minutes, which is the same as sending none.
    assert not mask & events.EVENT_JOB_EXECUTED


def test_a_pass_that_raised_names_its_job_and_its_cause(caplog):
    with caplog.at_level("ERROR"):
        main.report_job_trouble(
            _Event(events.EVENT_JOB_ERROR, "source_feed_sync", RuntimeError("no route"))
        )
    assert "source_feed_sync" in caplog.text
    # The class as well as the message: a mapped transport error often
    # stringifies to nothing at all, and then the class is all there is.
    assert "RuntimeError" in caplog.text
    assert "no route" in caplog.text


def test_a_skipped_run_is_reported_although_nothing_raised(caplog):
    """The event carries no exception, and it is the most invisible of the three."""
    with caplog.at_level("ERROR"):
        main.report_job_trouble(_Event(events.EVENT_JOB_MAX_INSTANCES, "source_chapter_sweep"))
    assert "source_chapter_sweep" in caplog.text
    assert "overran" in caplog.text
    # No exception on the event, so nothing may be invented about a cause.
    assert "None" not in caplog.text


def test_a_listener_that_cannot_send_still_writes_the_log_line(caplog):
    """Called with no running loop, which is what a synchronous caller is.

    APScheduler catches what a listener raises and then drops the event, so a
    listener that throws loses the report of the very failure it was woken for.
    """
    with caplog.at_level("ERROR"):
        main.report_job_trouble(_Event(events.EVENT_JOB_MISSED, "name_key_drain"))
    assert "name_key_drain" in caplog.text


@pytest.mark.asyncio
async def test_the_alert_names_the_condition_rather_than_the_occurrence(monkeypatch):
    """Two identical failures are one condition, and one alert an hour.

    The key is what the cooldown is measured against, so a run time or an
    attempt number in it would defeat the cooldown entirely.
    """
    sent = []

    async def record(key, text):
        sent.append((key, text))

    monkeypatch.setattr(main.telegram, "send_alert", record)
    main.report_job_trouble(
        _Event(events.EVENT_JOB_ERROR, "source_feed_sync", RuntimeError("no route"))
    )
    main.report_job_trouble(_Event(events.EVENT_JOB_MAX_INSTANCES, "source_feed_sync"))
    await asyncio.sleep(0)

    keys = [key for key, _ in sent]
    assert keys == ["job.source_feed_sync.error", "job.source_feed_sync.overran"]
    # The two ways one job can fail are two conditions: a pass that is
    # overrunning must not be silenced by an earlier pass that raised.
    assert len(set(keys)) == 2


@pytest.mark.asyncio
async def test_a_send_in_flight_is_held_until_it_finishes(monkeypatch):
    """`create_task` keeps only a weak reference to what it returns.

    Without somewhere to hold the task, a send can be collected mid-flight and
    the alert never arrives -- the one failure an alerting system cannot have.
    """
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(key, text):
        started.set()
        await release.wait()

    monkeypatch.setattr(main.telegram, "send_alert", slow)
    main.report_job_trouble(_Event(events.EVENT_JOB_MISSED, "name_key_drain"))
    await started.wait()

    assert len(main._alert_tasks) == 1
    release.set()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    # And released again once it is done, so a long-lived process does not
    # accumulate one entry per failure it ever reported.
    assert main._alert_tasks == set()


@pytest.mark.asyncio
async def test_the_memory_check_takes_no_lock_and_opens_no_session(monkeypatch):
    """The one pass that can still report while the infrastructure is down.

    Every other job here needs Redis, because `canary_store.write` reads
    before it writes and that is only safe with one writer per signal. The
    memory canary writes no row -- what it measures does not survive a restart
    and so neither does its memory of it -- and this test is what keeps
    somebody from quietly giving it a row, and with it a dependency on the
    two things it is most useful for reporting about.
    """

    def unavailable(*args, **kwargs):
        raise AssertionError("the memory check must not reach for this")

    monkeypatch.setattr(main.redis_lock_manager, "lock", unavailable)
    monkeypatch.setattr(main, "background_session", unavailable)
    monkeypatch.setattr(main.canaries, "check_process_memory", _noop)

    await main.check_process_memory_job()


async def _noop():
    return None
