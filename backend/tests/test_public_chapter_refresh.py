from fastapi import BackgroundTasks
import pytest
from starlette.requests import Request

from app.api import chapter_refresh
from app.main import app


def request(user_agent: str) -> Request:
    return Request({
        "type": "http",
        "headers": [(b"user-agent", user_agent.encode())],
    })


def test_catalog_chapter_get_is_read_only():
    route = next(
        route for route in app.router.routes
        if getattr(route, "path", "") == "/api/catalog/{title_id}/chapters"
    )
    assert route.methods == {"GET"}
    assert "refresh_title_sources" not in route.endpoint.__code__.co_names


@pytest.mark.asyncio
async def test_browser_refresh_queues_bounded_background_pass(monkeypatch):
    calls = []

    async def refresh(title_ids, *, skip_keys):
        calls.append((title_ids, skip_keys))

    monkeypatch.setattr(chapter_refresh, "refresh_title_sources", refresh)
    monkeypatch.setattr(
        chapter_refresh.settings,
        "BACKGROUND_SYNC_EXCLUDED_KEYS",
        frozenset({"mwx-disabled"}),
    )
    tasks = BackgroundTasks()

    answer = await chapter_refresh.request_chapter_refresh(
        35, tasks, request("Mozilla/5.0 Chrome/152.0"),
    )
    await tasks()

    assert answer == {"queued": True}
    assert calls == [([35], frozenset({"mwx-disabled"}))]


@pytest.mark.parametrize("user_agent", [
    "Googlebot/2.1 (+http://www.google.com/bot.html)",
    "Applebot/0.1",
    "Mozilla/5.0 (compatible; bingbot/2.0)",
])
@pytest.mark.asyncio
async def test_javascript_crawler_does_not_queue_provider_work(
    user_agent, monkeypatch,
):
    monkeypatch.setattr(
        chapter_refresh, "refresh_title_sources", lambda *args, **kwargs: None,
    )
    tasks = BackgroundTasks()

    answer = await chapter_refresh.request_chapter_refresh(
        35, tasks, request(user_agent),
    )

    assert answer == {"queued": False}
    assert tasks.tasks == []


def test_refresh_route_is_separate_from_catalog_reads():
    routes = {
        (route.path, frozenset(route.methods or set()))
        for route in app.router.routes
        if getattr(route, "path", "").startswith("/api/")
    }
    assert ("/api/refresh/{title_id}/chapters", frozenset({"POST"})) in routes
