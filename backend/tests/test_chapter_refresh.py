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
from app.services import chapter_refresh as chapter_refresh_module
from app.services.chapter_refresh import refresh_title_sources
from app.services.source_failures import SourceLoginRefused
from app.api.catalog import get_title_chapters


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
    # One pass over every source the title is mapped to, the default provider
    # included: they are synced per source, but by the same loop.
    assert [task.func for task in tasks.tasks] == [refresh_title_sources]
    assert tasks.tasks[0].args == ([7],)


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
    assert [task.func for task in tasks.tasks] == [refresh_title_sources]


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


@pytest.mark.asyncio
async def test_a_refused_sign_in_does_not_park_the_mapping(monkeypatch):
    """A wrong password is one fact about one source, not a bug per title.

    Parking writes a verdict a reader can see and sends a person a Telegram
    bug report. A source whose credential was rotated would produce one of
    each for every mapping the pass drew -- thirty a pass for mangabuff --
    while the only thing to say is that the account is wrong.
    """
    module = chapter_refresh_module

    class _Db:
        async def rollback(self):
            pass

    class _Session:
        async def __aenter__(self):
            return _Db()

        async def __aexit__(self, *exc):
            return False

    class _Sync:
        def __init__(self, db):
            pass

        async def sync_title_chapters(self, title_id, source_key=None):
            raise SourceLoginRefused("the sign-in form answered refused")

    stop = AsyncMock()
    monkeypatch.setattr(module, "background_session", lambda: _Session())
    monkeypatch.setattr(module, "SyncService", _Sync)
    monkeypatch.setattr(module, "_stop_source", stop)
    monkeypatch.setattr(module.redis_lock_manager, "shorten", AsyncMock())

    await module._refresh_one(1, 2, "mwx-mangabuff", "https://mangabuff.ru/manga/a")

    stop.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_missing_mwx_page_is_parked_without_a_parser_issue(monkeypatch):
    """A removed title URL is a stale mapping, not evidence of bad markup."""
    module = chapter_refresh_module

    class _Db:
        async def rollback(self):
            pass

    class _Session:
        async def __aenter__(self):
            return _Db()

        async def __aexit__(self, *exc):
            return False

    request = httpx.Request("GET", "https://example.test/title")
    missing = httpx.HTTPStatusError(
        "404", request=request, response=httpx.Response(404, request=request),
    )
    wrapped = ParserError("chapters not found")
    wrapped.__cause__ = missing

    class _Sync:
        def __init__(self, db):
            pass

        async def sync_title_chapters(self, title_id, source_key=None):
            raise wrapped

    stop = AsyncMock()
    monkeypatch.setattr(module, "background_session", lambda: _Session())
    monkeypatch.setattr(module, "SyncService", _Sync)
    monkeypatch.setattr(module, "_stop_source", stop)
    monkeypatch.setattr(module.redis_lock_manager, "shorten", AsyncMock())

    await module._refresh_one(1, 2, "mwx-mangapoisk", "https://example.test/title")

    stop.assert_awaited_once()
    assert stop.await_args.kwargs["report_parser_failure"] is False
