"""The refresh pass both a title page and the reading shelf run.

The tests that used to live in `test_chapter_refresh.py` and patch
`app.api.catalog` are here now: the loop moved to `app.services.chapter_refresh`
and patches against the old module would have gone on passing while testing
nothing at all.
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, SourceTitleMapping, Title
from app.services import chapter_refresh
from app.services.chapter_refresh import (
    MWX_CHAPTER_REFRESH_INTERVAL,
    MWX_CHAPTER_RETRY_INTERVAL,
    refresh_title_sources,
)
from app.vendor.mwx.engine import ParserError


@pytest.fixture(autouse=True)
def no_real_parser_notifications(monkeypatch):
    """A parser unit test must never reach configured external reporters."""
    monkeypatch.setattr(
        chapter_refresh, "send_bug_report", AsyncMock(return_value=False),
    )
    monkeypatch.setattr(
        chapter_refresh, "report_parser_failure", AsyncMock(return_value=False),
    )


def _claim_keeper(granted=True):
    """Stand-in for the module-global manager, recording what it was asked."""
    keeper = MagicMock()
    keeper.claim = AsyncMock(return_value=granted)
    keeper.shorten = AsyncMock()
    return keeper


def _mock_db():
    db = MagicMock()
    db.execute = AsyncMock()
    db.get = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


def _sessions(db=None, log=None):
    """A stand-in for `background_session`, noting when one opens and closes.

    The pass owns its sessions now rather than being handed one, so a test that
    cannot see them open and close cannot see the thing most worth checking:
    that no connection is held across a source request it is not making.
    """
    db = db or _mock_db()
    log = log if log is not None else []

    class _Session:
        async def __aenter__(self):
            log.append("open")
            return db

        async def __aexit__(self, *exc):
            log.append("close")
            return False

    return (lambda: _Session()), db, log


def _rows(*pairs):
    """(mapping_id, title_id, source_key, source_title_id) as the select returns."""
    return [
        (index + 1, title_id, source_key, f"https://example.test/{source_key}")
        for index, (title_id, source_key) in enumerate(pairs)
    ]


@pytest.fixture(autouse=True)
def _sources_under_test_are_registered(monkeypatch):
    """These tests name sources no build registers, so say they are built.

    The pass skips a mapping whose provider is gone, and without this the claim
    and retry behaviour under test would never be reached at all.
    """
    monkeypatch.setattr(
        chapter_refresh, "registered_provider", lambda key: SimpleNamespace(name=key)
    )


def _run(monkeypatch, rows, *, keeper=None, sync=None, log=None, **kwargs):
    """Drive one pass over `rows` with the module's collaborators replaced."""
    factory, db, log = _sessions(log=log)
    db.execute.return_value = SimpleNamespace(all=lambda: rows)
    monkeypatch.setattr(chapter_refresh, "background_session", factory)
    keeper = keeper or _claim_keeper()
    monkeypatch.setattr(chapter_refresh, "redis_lock_manager", keeper)
    service_cls = MagicMock()
    service_cls.return_value.sync_title_chapters = sync or AsyncMock(return_value=0)
    monkeypatch.setattr(chapter_refresh, "SyncService", service_cls)
    return factory, db, log, keeper, service_cls, kwargs


# --- the defect this commit exists for -------------------------------------


@pytest.mark.asyncio
async def test_every_mapped_source_is_refreshed_not_only_the_default_provider(
    monkeypatch,
):
    """The shelf asked `sync_title_chapters` with no source at all.

    That falls through to the configured default provider, so a title carrying
    four other sources had exactly one of them refreshed and the rest stayed as
    stale as the sweep last left them.
    """
    rows = _rows((7, "mangadex"), (7, "mwx-a"), (7, "mwx-b"), (7, "nyora-c"))
    _, _, _, _, service_cls, _ = _run(monkeypatch, rows)

    await refresh_title_sources([7])

    assert [
        call.args for call in service_cls.return_value.sync_title_chapters.await_args_list
    ] == [(7, "mangadex"), (7, "mwx-a"), (7, "mwx-b"), (7, "nyora-c")]


@pytest.mark.asyncio
async def test_a_title_without_a_default_provider_mapping_still_refreshes(monkeypatch):
    """Title 85603 in production: no MangaDex mapping, so every pass raised.

    `sync_title_chapters` looks the mapping up before it goes anywhere, so the
    LookupError cost a SELECT and a warning per home page load per reader, and
    the title's own sources were never asked at all.
    """
    rows = _rows((85603, "mwx-a"))
    _, _, _, _, service_cls, _ = _run(monkeypatch, rows)

    await refresh_title_sources([85603])

    service_cls.return_value.sync_title_chapters.assert_awaited_once_with(
        85603, "mwx-a"
    )


@pytest.mark.asyncio
async def test_an_excluded_source_is_never_contacted(monkeypatch):
    """The shelf hands its exclusion list in; the title page hands in nothing."""
    rows = _rows((7, "mwx-mangabuff"), (7, "mwx-a"))
    _, _, _, keeper, service_cls, _ = _run(monkeypatch, rows)

    await refresh_title_sources([7], skip_keys={"mwx-mangabuff"})

    service_cls.return_value.sync_title_chapters.assert_awaited_once_with(7, "mwx-a")
    assert [call.args[0] for call in keeper.claim.await_args_list] == [
        "chapter-refresh:7:mwx-a"
    ]


@pytest.mark.asyncio
async def test_the_title_page_contacts_a_source_the_shelf_would_skip(monkeypatch):
    """A reader who opened this title asked for it, so nothing gates it."""
    rows = _rows((7, "mwx-mangabuff"))
    _, _, _, _, service_cls, _ = _run(monkeypatch, rows)

    await refresh_title_sources([7])

    service_cls.return_value.sync_title_chapters.assert_awaited_once_with(
        7, "mwx-mangabuff"
    )


# --- sessions and slots ----------------------------------------------------


@pytest.mark.asyncio
async def test_each_source_gets_a_session_closed_before_the_next_one_opens(
    monkeypatch,
):
    """One session per source, never one across the loop.

    `sync_title_chapters` stamps the mapping before it goes to the network, so
    a session open across the loop holds a background connection for the sum of
    every source's request rather than for one of them. It would also carry one
    source's rollback into the next source's work.
    """
    rows = _rows((7, "mwx-a"), (7, "mwx-b"))
    log: list[str] = []

    async def sync(title_id, source_key):
        log.append(f"sync {source_key}")
        return 0

    _run(monkeypatch, rows, sync=AsyncMock(side_effect=sync), log=log)

    await refresh_title_sources([7])

    # The first open/close is the enumeration, which must also let go before
    # the first source is contacted.
    assert log == [
        "open", "close",
        "open", "sync mwx-a", "close",
        "open", "sync mwx-b", "close",
    ]


@pytest.mark.asyncio
async def test_the_slot_is_taken_before_a_session_is_opened(monkeypatch):
    """Otherwise the queue for a slot is a queue holding connections.

    That is the pool exhaustion the semaphore exists to prevent, so taking the
    two in the wrong order removes the whole point of having it.
    """
    rows = _rows((7, "mwx-a"))
    monkeypatch.setattr(chapter_refresh, "_refresh_slots", asyncio.Semaphore(1))
    _, _, log, _, _, _ = _run(monkeypatch, rows)
    await chapter_refresh._refresh_slots.acquire()

    pass_task = asyncio.create_task(refresh_title_sources([7]))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    # Enumeration has run and released its connection; the source has not.
    assert log == ["open", "close"]

    chapter_refresh._refresh_slots.release()
    await asyncio.wait_for(pass_task, 2)
    assert log == ["open", "close", "open", "close"]


@pytest.mark.asyncio
async def test_giving_up_on_a_slot_hands_the_claim_back(monkeypatch):
    """The claim is taken first, so a pass that did nothing must return it."""
    rows = _rows((7, "mwx-a"))
    monkeypatch.setattr(chapter_refresh, "_refresh_slots", asyncio.Semaphore(1))
    monkeypatch.setattr(chapter_refresh, "REFRESH_SLOT_WAIT_SECONDS", 0.01)
    _, _, log, keeper, service_cls, _ = _run(monkeypatch, rows)
    await chapter_refresh._refresh_slots.acquire()

    await asyncio.wait_for(refresh_title_sources([7]), 2)

    service_cls.return_value.sync_title_chapters.assert_not_awaited()
    keeper.shorten.assert_awaited_once_with(
        "chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


# --- budget ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_load_spends_its_budget_one_source_per_title_first(monkeypatch):
    """A title with five mappings must not use up the shelf's whole allowance.

    Eight cards carrying five sources each is forty source requests per home
    page load per reader, so the pass takes one source from each card, then a
    second from each, and stops. What it did not reach, the next load does.
    """
    rows = _rows(
        (1, "mwx-a"), (1, "mwx-b"), (1, "mwx-c"),
        (2, "mwx-a"), (2, "mwx-b"),
        (3, "mwx-a"),
    )
    _, _, _, _, service_cls, _ = _run(monkeypatch, rows)

    await refresh_title_sources([1, 2, 3], max_sources=3)

    assert [
        call.args for call in service_cls.return_value.sync_title_chapters.await_args_list
    ] == [(1, "mwx-a"), (2, "mwx-a"), (3, "mwx-a")]


@pytest.mark.asyncio
async def test_the_pass_stops_at_its_deadline_without_claiming_what_it_skips(
    monkeypatch,
):
    """A skipped pair must be left free, or the next load returns at the claim."""
    rows = _rows((7, "mwx-a"), (7, "mwx-b"))
    _, _, _, keeper, service_cls, _ = _run(monkeypatch, rows)
    ticks = iter([0, 0, 99])

    await refresh_title_sources([7], budget_seconds=10, clock=lambda: next(ticks))

    service_cls.return_value.sync_title_chapters.assert_awaited_once_with(7, "mwx-a")
    assert [call.args[0] for call in keeper.claim.await_args_list] == [
        "chapter-refresh:7:mwx-a"
    ]


# --- who may be parked, and who may not ------------------------------------


@pytest.mark.asyncio
async def test_a_parser_source_is_stopped_and_reported(monkeypatch):
    rows = _rows((7, "mwx-a"))
    _, db, _, keeper, _, _ = _run(
        monkeypatch, rows,
        sync=AsyncMock(side_effect=ParserError("source needs an adapter")),
    )
    mapping = SimpleNamespace(chapter_refresh_error=None, chapter_refresh_failed_at=None)
    db.get.return_value = mapping
    report = AsyncMock(return_value=True)
    github_report = AsyncMock(return_value=False)
    monkeypatch.setattr(chapter_refresh, "send_bug_report", report)
    monkeypatch.setattr(chapter_refresh, "report_parser_failure", github_report)

    await refresh_title_sources([7])

    assert mapping.chapter_refresh_error == "source needs an adapter"
    assert mapping.chapter_refresh_failed_at is not None
    report.assert_awaited_once()
    github_report.assert_awaited_once_with(
        title_id=7,
        source_key="mwx-a",
        source_name="mwx-a",
        source_title_id="https://example.test/mwx-a",
        exc=ANY,
    )
    keeper.shorten.assert_awaited_once_with(
        "chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_github_issue_replaces_the_telegram_parser_report(monkeypatch):
    rows = _rows((7, "mwx-a"))
    _, db, _, _, _, _ = _run(
        monkeypatch, rows,
        sync=AsyncMock(side_effect=ParserError("source needs an adapter")),
    )
    db.get.return_value = SimpleNamespace(
        chapter_refresh_error=None, chapter_refresh_failed_at=None
    )
    github_report = AsyncMock(return_value=True)
    telegram_report = AsyncMock(return_value=True)
    monkeypatch.setattr(chapter_refresh, "report_parser_failure", github_report)
    monkeypatch.setattr(chapter_refresh, "send_bug_report", telegram_report)

    await refresh_title_sources([7])

    github_report.assert_awaited_once()
    telegram_report.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_default_provider_is_never_parked_by_a_refresh(monkeypatch):
    """MangaDex is one key across tens of thousands of mappings.

    `chapter_refresh_error` keeps a mapping out of this pass and out of the
    sweep until a person clears it. This pass runs on every home page load of
    every reader, so an hour of 403 from MangaDex's edge would park thousands
    of titles and send a Telegram report for each one. Only a source whose
    markup our own adapter parses can be stopped this way.
    """
    rows = _rows((7, "mangadex"))
    request = httpx.Request("GET", "https://api.mangadex.org/manga/x/feed")
    _, db, _, keeper, _, _ = _run(
        monkeypatch, rows,
        sync=AsyncMock(side_effect=httpx.HTTPStatusError(
            "missing", request=request, response=httpx.Response(404, request=request)
        )),
    )
    report = AsyncMock(return_value=True)
    monkeypatch.setattr(chapter_refresh, "send_bug_report", report)

    await refresh_title_sources([7])

    db.get.assert_not_awaited()
    report.assert_not_awaited()
    keeper.shorten.assert_awaited_once_with(
        "chapter-refresh:7", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_a_permanent_http_failure_stops_a_parser_source(monkeypatch):
    rows = _rows((7, "mwx-a"))
    request = httpx.Request("GET", "https://example.test/mwx-a")
    _, db, _, _, _, _ = _run(
        monkeypatch, rows,
        sync=AsyncMock(side_effect=httpx.HTTPStatusError(
            "missing", request=request, response=httpx.Response(404, request=request)
        )),
    )
    mapping = SimpleNamespace(chapter_refresh_error=None, chapter_refresh_failed_at=None)
    db.get.return_value = mapping
    monkeypatch.setattr(chapter_refresh, "send_bug_report", AsyncMock(return_value=True))

    await refresh_title_sources([7])

    assert mapping.chapter_refresh_error == "missing"


@pytest.mark.asyncio
async def test_a_transient_http_failure_leaves_the_source_alone(monkeypatch):
    """Rate limiting and timeouts say nothing about whether we can parse."""
    rows = _rows((7, "mwx-a"))
    request = httpx.Request("GET", "https://example.test/mwx-a")
    _, db, _, keeper, _, _ = _run(
        monkeypatch, rows,
        sync=AsyncMock(side_effect=httpx.HTTPStatusError(
            "slow down", request=request, response=httpx.Response(429, request=request)
        )),
    )

    await refresh_title_sources([7])

    db.get.assert_not_awaited()
    keeper.shorten.assert_awaited_once_with(
        "chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_a_network_failure_wrapped_in_a_parser_error_is_transient(monkeypatch):
    """The MWX engine wraps HTTP and network failures in ParserError."""
    import urllib.error

    rows = _rows((7, "mwx-a"))
    failure = ParserError("could not read")
    failure.__cause__ = urllib.error.URLError("connection reset")
    _, db, _, _, _, _ = _run(monkeypatch, rows, sync=AsyncMock(side_effect=failure))

    await refresh_title_sources([7])

    db.get.assert_not_awaited()


# --- claims ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_refresh_that_imported_nothing_lets_the_next_visit_try_again(
    monkeypatch,
):
    """The claim is taken before the work, so failure must give most of it back.

    A reader's first visit is the one with nothing stored yet. One SSL reset
    used to hold the title silent for half an hour, with no row written and
    nothing in the log to say why the visits that returned at the claim did.
    """
    rows = _rows((7, "mwx-a"), (7, "mwx-b"))
    _, _, _, keeper, _, _ = _run(
        monkeypatch, rows, sync=AsyncMock(side_effect=OSError("reset"))
    )

    await refresh_title_sources([7])

    assert [call.args for call in keeper.shorten.await_args_list] == [
        ("chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL),
        ("chapter-refresh:7:mwx-b", MWX_CHAPTER_RETRY_INTERVAL),
    ]


@pytest.mark.asyncio
async def test_one_source_succeeding_does_not_delay_the_failed_source_retry(
    monkeypatch,
):
    """Each source owns its interval, so one success cannot silence a failure."""
    rows = _rows((7, "mwx-a"), (7, "mwx-b"))
    _, _, _, keeper, _, _ = _run(
        monkeypatch, rows, sync=AsyncMock(side_effect=[OSError("reset"), 12])
    )

    await refresh_title_sources([7])

    keeper.shorten.assert_awaited_once_with(
        "chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_a_source_with_no_new_chapters_counts_as_a_successful_pass(monkeypatch):
    """Nothing to import is an answer; only a source that failed is not."""
    rows = _rows((7, "mwx-a"))
    _, _, _, keeper, _, _ = _run(monkeypatch, rows)

    await refresh_title_sources([7])

    keeper.shorten.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_visit_that_did_not_win_the_claim_cannot_shorten_it(monkeypatch):
    """Otherwise the second reader of a busy title cuts short the first's slot."""
    rows = _rows((7, "mwx-a"))
    _, _, _, keeper, service_cls, _ = _run(
        monkeypatch, rows, keeper=_claim_keeper(granted=False)
    )

    await refresh_title_sources([7])

    service_cls.return_value.sync_title_chapters.assert_not_awaited()
    keeper.shorten.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_default_provider_shares_the_claim_the_title_page_already_took(
    monkeypatch,
):
    """Its own key and its own ten minutes, not a second budget beside them."""
    rows = _rows((7, "mangadex"), (7, "mwx-a"))
    _, _, _, keeper, _, _ = _run(monkeypatch, rows)

    await refresh_title_sources([7])

    assert [call.args for call in keeper.claim.await_args_list] == [
        ("chapter-refresh:7",), ("chapter-refresh:7:mwx-a",)
    ]
    assert [call.kwargs["ttl"] for call in keeper.claim.await_args_list] == [
        chapter_refresh.CHAPTER_REFRESH_INTERVAL, MWX_CHAPTER_REFRESH_INTERVAL
    ]


@pytest.mark.asyncio
async def test_a_cancelled_refresh_still_gives_the_claim_back(monkeypatch):
    """Cancellation is a BaseException, so `except Exception` would miss it.

    Shutdown mid-refresh left exactly the same dead claim behind as a failure.
    """
    rows = _rows((7, "mwx-a"))
    _, _, _, keeper, _, _ = _run(
        monkeypatch, rows, sync=AsyncMock(side_effect=asyncio.CancelledError())
    )

    with pytest.raises(asyncio.CancelledError):
        await refresh_title_sources([7])

    keeper.shorten.assert_awaited_once_with(
        "chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_a_mapping_whose_source_is_gone_is_skipped_without_a_retry(monkeypatch):
    """A source this build no longer registers must cost nothing per page load.

    Its LookupError used to land in the generic handler, which rolls back, logs
    a warning and shortens the claim to a minute -- so every visit to every
    title the dropped source was mapped to hammered the same dead lookup for as
    long as the mappings lived, which is forever.
    """
    rows = _rows((7, "mwx-yagami"))
    _, _, _, keeper, service_cls, _ = _run(monkeypatch, rows)
    monkeypatch.setattr(chapter_refresh, "registered_provider", lambda key: None)

    await refresh_title_sources([7])

    keeper.claim.assert_not_awaited()
    keeper.shorten.assert_not_awaited()
    service_cls.return_value.sync_title_chapters.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_local_mapping_is_never_asked(monkeypatch):
    """LocalChapterProvider reads our own rows and would write them back."""
    rows = _rows((7, "local"), (7, "mwx-a"))
    _, _, _, _, service_cls, _ = _run(monkeypatch, rows)

    await refresh_title_sources([7])

    service_cls.return_value.sync_title_chapters.assert_awaited_once_with(7, "mwx-a")


@pytest.mark.asyncio
async def test_a_failed_enumeration_does_not_take_the_response_down(monkeypatch):
    """This runs after the response, but an exception here still reaches logs."""
    factory, db, _ = _sessions()
    db.execute.side_effect = OSError("pool timeout")
    monkeypatch.setattr(chapter_refresh, "background_session", factory)

    await refresh_title_sources([7])


# --- the enumeration itself, against a real database -----------------------


@pytest.mark.asyncio
async def test_enumeration_skips_parked_rows_and_takes_the_stalest_first():
    """Filters and ordering a MagicMock session cannot check at all."""
    from datetime import datetime, timedelta, timezone

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with session_factory() as db:
        db.add(Title(id=7, mangadex_id="manga-7", title="T"))
        db.add_all([
            SourceTitleMapping(title_id=7, source_key="local", source_title_id="1"),
            SourceTitleMapping(title_id=7, source_key="mwx-parked", source_title_id="2",
                               chapter_refresh_error="adapter is blind"),
            SourceTitleMapping(title_id=7, source_key="mwx-never", source_title_id="3"),
            SourceTitleMapping(title_id=7, source_key="mwx-old", source_title_id="4",
                               chapters_refreshed_at=now - timedelta(days=2)),
            SourceTitleMapping(title_id=7, source_key="mwx-fresh", source_title_id="5",
                               chapters_refreshed_at=now),
        ])
        await db.commit()

    with patch.object(chapter_refresh, "background_session", session_factory), \
            patch.object(chapter_refresh, "registered_provider",
                         lambda key: SimpleNamespace(name=key)):
        pairs = await chapter_refresh._due_pairs([7], frozenset())

    assert [source_key for _, _, source_key, _ in pairs] == [
        "mwx-never", "mwx-old", "mwx-fresh"
    ]
    await engine.dispose()
