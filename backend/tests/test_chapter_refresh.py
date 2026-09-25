import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import httpx
from fastapi import BackgroundTasks

from app.services.sync_service import SyncService
from app.services.chapter_providers import SourceChapter
from app.services.chapter_providers.base import ChapterBatch, ProviderCapabilities
from app.vendor.mwx.engine import ParserError
from app.api.catalog import (
    MWX_CHAPTER_RETRY_INTERVAL,
    _refresh_chapters_in_background,
    _refresh_mwx_chapters,
    _refresh_mwx_chapters_in_background,
    get_title_chapters,
)


class _Result:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: self._rows)

    def all(self):
        return self._rows


def _mock_db():
    db = MagicMock()
    db.execute = AsyncMock()
    db.get = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.flush = AsyncMock()
    return db


def _legacy_sync(db):
    """Isolate legacy chapter assertions from the separately tested dual-write."""
    sync = SyncService(db)
    sync._sync_provider_records = AsyncMock()
    return sync


@pytest.mark.asyncio
async def test_chapter_fetch_paginates_all_feed_pages():
    db = _mock_db()
    sync = _legacy_sync(db)
    first_page = {"data": [{"id": str(i)} for i in range(100)], "total": 101}
    second_page = {"data": [{"id": "last"}], "total": 101}

    with patch(
        "app.services.sync_service.mangadex_service.get_chapters",
        AsyncMock(side_effect=[first_page, second_page]),
    ) as get_chapters:
        chapters = await sync._fetch_all_chapters("manga-1", "ru")

    assert len(chapters) == 101
    assert get_chapters.await_args_list[1].kwargs["offset"] == 100


@pytest.mark.asyncio
async def test_a_whole_feed_source_is_asked_once_rather_than_page_by_page():
    """Paging a source that does not page means fetching the same list again.

    The scrapers hand back a title's entire chapter list and slice it locally,
    so the second page costs exactly as much as the first. A long title turned
    into dozens of identical scrapes and then timed out with nothing stored.
    """
    provider = MagicMock()
    provider.capabilities = ProviderCapabilities(
        provides_pages=True,
        allows_embedding=False,
        allows_proxying=True,
        supported_languages=frozenset({"en"}),
        chapter_page_size=None,
    )
    items = tuple(
        SourceChapter(source_id=str(i), chapter_number=str(i), language="en", pages_count=1)
        for i in range(250)
    )
    provider.get_chapters = AsyncMock(return_value=ChapterBatch(items=items, total=250))
    sync = SyncService(_mock_db(), chapter_provider=provider)

    chapters = await sync._fetch_all_chapters("some-title", "en")

    assert len(chapters) == 250
    provider.get_chapters.assert_awaited_once()
    assert provider.get_chapters.await_args.kwargs["offset"] == 0


@pytest.mark.asyncio
async def test_sync_requests_all_supported_languages():
    db = _mock_db()
    rows = _Result(rows=[])
    db.execute.return_value = rows
    sync = _legacy_sync(db)
    russian = SourceChapter(source_id="ru-1", chapter_number="1", language="ru", pages_count=10)
    english = SourceChapter(source_id="en-2", chapter_number="2", language="en", pages_count=10)
    sync._fetch_all_chapters = AsyncMock(side_effect=[[russian], [english], [], [], []])

    count = await sync.sync_chapters("manga-1", 7)

    assert count == 2
    assert [call.args[1] for call in sync._fetch_all_chapters.await_args_list] == [
        "ru", "en", "ja", "ko", "zh"
    ]
    assert db.add.call_count == 2
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_sync_keeps_external_chapter_without_mangadex_pages():
    db = _mock_db()
    db.execute.return_value = _Result(rows=[])
    sync = _legacy_sync(db)
    external_url = "https://mangaplus.shueisha.co.jp/viewer/1"
    external = SourceChapter(
        source_id="external-1",
        chapter_number="1",
        language="en",
        external_url=external_url,
    )
    sync._fetch_all_chapters = AsyncMock(side_effect=[[], [external], [], [], []])

    assert await sync.sync_chapters("manga-1", 7) == 1
    saved = db.add.call_args.args[0]
    assert saved.pages_count == 0
    assert saved.external_url == external_url


@pytest.mark.asyncio
async def test_sync_skips_unavailable_chapter_without_pages_or_external_url():
    db = _mock_db()
    db.execute.return_value = _Result(rows=[])
    sync = _legacy_sync(db)
    unavailable = SourceChapter(source_id="missing-1", chapter_number="1", language="en")
    sync._fetch_all_chapters = AsyncMock(side_effect=[[], [unavailable], [], [], []])

    assert await sync.sync_chapters("manga-1", 7) == 0
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_saved_chapters_are_served_without_waiting_for_the_provider():
    """The reader gets the list we already have; the provider is asked afterwards.

    Refreshing first put a site we do not control on the critical path of every
    title page, and an unreachable one cost seconds of retries per open.
    """
    db = _mock_db()
    title = SimpleNamespace(id=7, mangadex_id="manga-1")
    saved = SimpleNamespace(chapter_number="1")
    db.execute.side_effect = [_Result(scalar=title), _Result(rows=[]), _Result(rows=[saved])]
    tasks = BackgroundTasks()

    with patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(return_value=0)
        result = await get_title_chapters(7, tasks, db)

    assert result == [saved]
    service_cls.return_value.sync_title_chapters.assert_not_awaited()
    # Both refreshes are queued: the active provider's, and the MWX sources',
    # which are synced per source and so cannot share the first one's call.
    assert [task.func for task in tasks.tasks] == [
        _refresh_chapters_in_background,
        _refresh_mwx_chapters_in_background,
    ]


@pytest.mark.asyncio
async def test_an_empty_list_is_served_while_refresh_runs_in_background():
    """A first visit renders immediately instead of waiting on external sites."""
    db = _mock_db()
    title = SimpleNamespace(id=7, mangadex_id="manga-1")
    db.execute.side_effect = [_Result(scalar=title), _Result(rows=[]), _Result(rows=[])]
    tasks = BackgroundTasks()

    with patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(return_value=1)
        result = await get_title_chapters(7, tasks, db)

    assert result == []
    service_cls.return_value.sync_title_chapters.assert_not_awaited()
    assert [task.func for task in tasks.tasks] == [
        _refresh_chapters_in_background,
        _refresh_mwx_chapters_in_background,
    ]


@pytest.mark.asyncio
async def test_sync_keeps_same_chapter_number_in_different_languages():
    db = _mock_db()
    db.execute.return_value = _Result(rows=[])
    sync = _legacy_sync(db)
    russian = SourceChapter(source_id="ru-1", chapter_number="1", language="ru", pages_count=10)
    english = SourceChapter(source_id="en-1", chapter_number="1", language="en", pages_count=12)
    sync._fetch_all_chapters = AsyncMock(side_effect=[[russian], [english], [], [], []])

    assert await sync.sync_chapters("manga-1", 7) == 2
    assert {call.args[0].language for call in db.add.call_args_list} == {"ru", "en"}


@pytest.mark.asyncio
async def test_sync_updates_unique_chapter_counts_per_language():
    db = _mock_db()
    title = SimpleNamespace(chapter_counts_by_language={})
    db.execute.side_effect = [_Result(rows=[]), _Result(scalar=title)]
    sync = _legacy_sync(db)
    ru_1 = SourceChapter(source_id="ru-1", chapter_number="1", language="ru", pages_count=10)
    ru_1_alt = SourceChapter(source_id="ru-1-alt", chapter_number="1", language="ru", pages_count=11)
    en_1 = SourceChapter(source_id="en-1", chapter_number="1", language="en", pages_count=12)
    en_2 = SourceChapter(source_id="en-2", chapter_number="2", language="en", pages_count=12)
    sync._fetch_all_chapters = AsyncMock(side_effect=[[ru_1, ru_1_alt], [en_1, en_2], [], [], []])

    await sync.sync_chapters("manga-1", 7)

    assert title.chapter_counts_by_language == {"en": 2, "ru": 1}


@pytest.mark.asyncio
async def test_get_title_chapters_can_filter_by_translation_language():
    db = _mock_db()
    title = SimpleNamespace(id=7, mangadex_id="manga-1")
    english = SimpleNamespace(chapter_number="1", language="en")
    db.execute.side_effect = [_Result(scalar=title), _Result(rows=[]), _Result(rows=[english])]

    with patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(return_value=0)
        result = await get_title_chapters(7, BackgroundTasks(), db, language="en")

    assert result == [english]
    assert "chapters.language" in str(db.execute.await_args_list[2].args[0])


def _claim_keeper(granted=True):
    """Stand-in for the module-global manager, recording what it was asked."""
    keeper = MagicMock()
    keeper.claim = AsyncMock(return_value=granted)
    keeper.shorten = AsyncMock()
    return keeper


def _mapping(source_key: str, mapping_id: int = 1):
    return SimpleNamespace(
        id=mapping_id,
        source_key=source_key,
        source_title_id=f"https://example.test/{source_key}",
        chapter_refresh_error=None,
        chapter_refresh_failed_at=None,
    )


@pytest.fixture(autouse=True)
def _sources_under_test_are_registered(monkeypatch):
    """These tests name sources no build registers, so say they are built.

    The refresh loop skips a mapping whose provider is gone, and without this
    the claim and retry behaviour under test would never be reached at all.
    """
    monkeypatch.setattr(
        "app.api.catalog.registered_provider", lambda key: SimpleNamespace(name=key)
    )


@pytest.mark.asyncio
async def test_a_refresh_that_imported_nothing_lets_the_next_visit_try_again():
    """The claim is taken before the work, so failure must give most of it back.

    A reader's first visit is the one with nothing stored yet. One SSL reset
    used to hold the title silent for half an hour, with no row written and
    nothing in the log for the visits that returned at the claim.
    """
    db = _mock_db()
    db.execute.return_value = _Result(rows=[_mapping("mwx-a"), _mapping("mwx-b", 2)])
    keeper = _claim_keeper()

    with patch("app.api.catalog.redis_lock_manager", keeper),             patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(side_effect=OSError("reset"))
        await _refresh_mwx_chapters(7, db)

    assert [call.args for call in keeper.shorten.await_args_list] == [
        ("mwx-chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL),
        ("mwx-chapter-refresh:7:mwx-b", MWX_CHAPTER_RETRY_INTERVAL),
    ]


@pytest.mark.asyncio
async def test_one_source_succeeding_does_not_delay_the_failed_source_retry():
    """Each source owns its interval, so one success cannot silence a failure."""
    db = _mock_db()
    db.execute.return_value = _Result(rows=[_mapping("mwx-a"), _mapping("mwx-b", 2)])
    keeper = _claim_keeper()

    with patch("app.api.catalog.redis_lock_manager", keeper),             patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(
            side_effect=[OSError("reset"), 12]
        )
        await _refresh_mwx_chapters(7, db)

    keeper.shorten.assert_awaited_once_with(
        "mwx-chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_a_source_with_no_new_chapters_counts_as_a_successful_pass():
    """Nothing to import is an answer; only a source that failed is not."""
    db = _mock_db()
    db.execute.return_value = _Result(rows=[_mapping("mwx-a")])
    keeper = _claim_keeper()

    with patch("app.api.catalog.redis_lock_manager", keeper),             patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(return_value=0)
        await _refresh_mwx_chapters(7, db)

    keeper.shorten.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_visit_that_did_not_win_the_claim_cannot_shorten_it():
    """Otherwise the second reader of a busy title cuts short the first's slot."""
    db = _mock_db()
    db.execute.return_value = _Result(rows=[_mapping("mwx-a")])
    keeper = _claim_keeper(granted=False)

    with patch("app.api.catalog.redis_lock_manager", keeper),             patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock()
        await _refresh_mwx_chapters(7, db)

    service_cls.return_value.sync_title_chapters.assert_not_awaited()
    keeper.shorten.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_cancelled_refresh_still_gives_the_claim_back():
    """Cancellation is a BaseException, so `except Exception` would miss it.

    Shutdown mid-refresh left exactly the same dead claim behind as a failure.
    """
    db = _mock_db()
    db.execute.return_value = _Result(rows=[_mapping("mwx-a")])
    keeper = _claim_keeper()

    with patch("app.api.catalog.redis_lock_manager", keeper),             patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(
            side_effect=asyncio.CancelledError()
        )
        with pytest.raises(asyncio.CancelledError):
            await _refresh_mwx_chapters(7, db)

    keeper.shorten.assert_awaited_once_with(
        "mwx-chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_parser_failure_stops_that_source_and_reports_it_once():
    db = _mock_db()
    mapping = _mapping("mwx-a")
    db.execute.return_value = _Result(rows=[mapping])
    db.get.return_value = mapping
    keeper = _claim_keeper()

    with patch("app.api.catalog.redis_lock_manager", keeper), \
            patch("app.api.catalog.send_bug_report", AsyncMock(return_value=True)) as report, \
            patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(
            side_effect=ParserError("source needs an adapter")
        )
        await _refresh_mwx_chapters(7, db)

    assert mapping.chapter_refresh_error == "source needs an adapter"
    assert mapping.chapter_refresh_failed_at is not None
    db.commit.assert_awaited_once()
    report.assert_awaited_once()
    keeper.shorten.assert_awaited_once_with(
        "mwx-chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )

    # The persisted state prevents another request and another Telegram report.
    service_cls.return_value.sync_title_chapters.reset_mock()
    report.reset_mock()
    await _refresh_mwx_chapters(7, db)
    service_cls.return_value.sync_title_chapters.assert_not_awaited()
    report.assert_not_awaited()


@pytest.mark.asyncio
async def test_permanent_http_failure_stops_source_and_reports_it():
    db = _mock_db()
    mapping = _mapping("mwx-a")
    db.execute.return_value = _Result(rows=[mapping])
    db.get.return_value = mapping
    keeper = _claim_keeper()
    request = httpx.Request("GET", mapping.source_title_id)
    response = httpx.Response(404, request=request)

    with patch("app.api.catalog.redis_lock_manager", keeper), \
            patch("app.api.catalog.send_bug_report", AsyncMock(return_value=True)) as report, \
            patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock(
            side_effect=httpx.HTTPStatusError("missing", request=request, response=response)
        )
        await _refresh_mwx_chapters(7, db)

    assert mapping.chapter_refresh_error == "missing"
    report.assert_awaited_once()
    keeper.shorten.assert_awaited_once_with(
        "mwx-chapter-refresh:7:mwx-a", MWX_CHAPTER_RETRY_INTERVAL
    )


@pytest.mark.asyncio
async def test_a_mapping_whose_source_is_gone_is_skipped_without_a_retry(monkeypatch):
    """A source this build no longer registers must cost nothing per page view.

    Its LookupError used to land in the generic handler below, which rolls back,
    logs a warning and shortens the claim to a minute -- so every visit to every
    title the dropped source was mapped to hammered the same dead lookup for as
    long as the mappings lived, which is forever.
    """
    monkeypatch.setattr("app.api.catalog.registered_provider", lambda key: None)
    db = _mock_db()
    db.execute.return_value = _Result(rows=[_mapping("mwx-yagami")])
    keeper = _claim_keeper()

    with patch("app.api.catalog.redis_lock_manager", keeper), \
            patch("app.api.catalog.SyncService") as service_cls:
        service_cls.return_value.sync_title_chapters = AsyncMock()
        await _refresh_mwx_chapters(7, db)

    keeper.claim.assert_not_awaited()
    keeper.shorten.assert_not_awaited()
    service_cls.return_value.sync_title_chapters.assert_not_awaited()
