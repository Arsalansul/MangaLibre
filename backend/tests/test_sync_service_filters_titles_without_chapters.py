from unittest.mock import AsyncMock, patch

import httpx
import pytest
from tenacity import RetryError, retry, stop_after_attempt

from app.services.sync_service import SyncService


@pytest.mark.asyncio
async def test_sync_full_catalog_retries_on_empty_page():
    sync = SyncService(AsyncMock())
    sync.db = AsyncMock()
    sync.db.execute = AsyncMock()
    sync.db.commit = AsyncMock()
    sync.db.flush = AsyncMock()
    sync.db.refresh = AsyncMock()

    manga_pages = [
        {"data": []},
        {"data": []},
        {"data": [{"id": "manga-1", "attributes": {"title": {"ru": "Valid title"}}, "relationships": []}]},
    ]

    with patch("app.services.sync_service.mangadex_service.get_manga_list", AsyncMock(side_effect=manga_pages)) as get_manga_list:
        with patch("app.services.sync_service.asyncio.sleep", AsyncMock()) as sleep_mock:
            with patch.object(SyncService, "sync_manga", AsyncMock()) as sync_manga:
                result = await sync.sync_full_catalog(limit_per_page=100)

    assert result == 1
    assert get_manga_list.await_count == 3
    assert sleep_mock.await_count == 2
    assert sync_manga.await_count == 1


@pytest.mark.asyncio
async def test_sync_full_catalog_stops_on_retry_error_wrapping_http_400():
    sync = SyncService(AsyncMock())
    sync.db = AsyncMock()
    sync.db.execute = AsyncMock()
    sync.db.commit = AsyncMock()
    sync.db.flush = AsyncMock()
    sync.db.refresh = AsyncMock()

    response = httpx.Response(
        status_code=400,
        request=httpx.Request("GET", "https://api.mangadex.org/manga"),
    )
    http_error = httpx.HTTPStatusError("400 Bad Request", request=response.request, response=response)

    @retry(stop=stop_after_attempt(1))
    async def raise_400():
        raise http_error

    try:
        await raise_400()
    except RetryError as retry_error:
        wrapped_error = retry_error
    else:
        raise AssertionError("Expected RetryError to be raised")

    with patch("app.services.sync_service.mangadex_service.get_manga_list", AsyncMock(side_effect=wrapped_error)):
        result = await sync.sync_full_catalog(limit_per_page=100)

    assert result == 0


@pytest.mark.asyncio
async def test_sync_full_catalog_uses_created_at_cursor_instead_of_deep_offset():
    sync = SyncService(AsyncMock())
    sync.db = AsyncMock()
    sync.db.execute = AsyncMock()
    sync.db.commit = AsyncMock()
    sync.db.flush = AsyncMock()
    sync.db.refresh = AsyncMock()

    batch_one = [
        {"id": "manga-1", "attributes": {"title": {"ru": "Old title"}, "createdAt": "2024-01-01T00:00:00Z"}, "relationships": []},
        {"id": "manga-2", "attributes": {"title": {"ru": "Older title"}, "createdAt": "2024-01-02T00:00:00Z"}, "relationships": []},
    ]
    batch_two = [
        {"id": "manga-3", "attributes": {"title": {"ru": "Newer title"}, "createdAt": "2024-01-03T00:00:00Z"}, "relationships": []},
    ]

    with patch("app.services.sync_service.mangadex_service.get_manga_list", AsyncMock(side_effect=[{"data": batch_one}, {"data": batch_two}])) as get_manga_list:
        with patch.object(SyncService, "sync_manga", AsyncMock()) as sync_manga:
            result = await sync.sync_full_catalog(limit_per_page=2)

    assert result == 3
    assert get_manga_list.await_count == 2
    assert get_manga_list.await_args_list[0].kwargs["offset"] == 0
    assert get_manga_list.await_args_list[0].kwargs["order"] == {"createdAt": "asc"}
    assert get_manga_list.await_args_list[0].kwargs["use_cache"] is False
    assert get_manga_list.await_args_list[1].kwargs["created_at_since"] == "2024-01-02T00:00:00"
    assert sync_manga.await_count == 3


@pytest.mark.asyncio
async def test_sync_full_catalog_moves_past_more_than_fifty_pages():
    sync = SyncService(AsyncMock())
    page_size = 1
    pages = [
        {"data": [{"id": f"manga-{index}", "attributes": {"createdAt": f"2024-01-01T00:{index:02d}:00Z"}}]}
        for index in range(51)
    ]
    pages.extend([{"data": []}, {"data": []}, {"data": []}])

    with patch(
        "app.services.sync_service.mangadex_service.get_manga_list",
        AsyncMock(side_effect=pages),
    ) as get_manga_list:
        with patch("app.services.sync_service.asyncio.sleep", AsyncMock()):
            with patch.object(SyncService, "_sync_manga_batch", AsyncMock(return_value=1)):
                result = await sync.sync_full_catalog(limit_per_page=page_size)

    assert result == 51
    assert get_manga_list.await_count == 54


@pytest.mark.asyncio
async def test_sync_full_catalog_stops_when_created_at_cursor_does_not_advance():
    sync = SyncService(AsyncMock())
    sync.db = AsyncMock()
    sync.db.execute = AsyncMock()
    sync.db.commit = AsyncMock()
    sync.db.flush = AsyncMock()
    sync.db.refresh = AsyncMock()

    response = httpx.Response(
        status_code=400,
        request=httpx.Request("GET", "https://api.mangadex.org/manga"),
    )
    http_error = httpx.HTTPStatusError("400 Bad Request", request=response.request, response=response)
    first_created_at = "2024-01-10T00:00:00Z"

    async def fake_get_manga_list(**kwargs):
        if kwargs.get("offset") == 0 and kwargs.get("created_at_since") is None:
            return {"data": [{"id": "manga-1", "attributes": {"title": {"ru": "One title"}, "createdAt": first_created_at}, "relationships": []}]}
        raise http_error

    with patch("app.services.sync_service.mangadex_service.get_manga_list", AsyncMock(side_effect=fake_get_manga_list)) as get_manga_list:
        with patch.object(SyncService, "sync_manga", AsyncMock()) as sync_manga:
            result = await sync.sync_full_catalog(limit_per_page=1)

    assert result == 1
    assert get_manga_list.await_count == 2
    assert get_manga_list.await_args_list[1].kwargs["created_at_since"] == "2024-01-10T00:00:00"
    assert sync_manga.await_count == 1


@pytest.mark.asyncio
async def test_sync_full_catalog_normalizes_created_at_for_mangadex_compatibility():
    sync = SyncService(AsyncMock())
    assert sync._normalize_created_at_for_mangadex("2018-01-20T05:17:45+00:00") == "2018-01-20T05:17:45"
    assert sync._normalize_created_at_for_mangadex("2018-01-20T05:17:45Z") == "2018-01-20T05:17:45"
    assert sync._normalize_created_at_for_mangadex(None) is None


@pytest.mark.asyncio
async def test_sync_full_catalog_syncs_metadata_for_all_titles_without_chapter_precheck():
    sync = SyncService(AsyncMock())
    sync.db = AsyncMock()
    sync.db.execute = AsyncMock()
    sync.db.commit = AsyncMock()
    sync.db.flush = AsyncMock()
    sync.db.refresh = AsyncMock()

    manga_list = [
        {"id": "manga-1", "attributes": {"title": {"ru": "Valid title"}, "createdAt": "2024-01-01T00:00:00Z"}, "relationships": []},
        {"id": "manga-2", "attributes": {"title": {"ru": "Empty title"}, "createdAt": "2024-01-02T00:00:00Z"}, "relationships": []},
    ]

    with patch("app.services.sync_service.mangadex_service.get_manga_list", AsyncMock(return_value={"data": manga_list})):
        with patch.object(SyncService, "sync_manga", AsyncMock()) as sync_manga:
            result = await sync.sync_full_catalog(limit_per_page=100)

    assert result == 2
    assert sync_manga.await_count == 2
    assert [call.args[0]["id"] for call in sync_manga.await_args_list] == ["manga-1", "manga-2"]
