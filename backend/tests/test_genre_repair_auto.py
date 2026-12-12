import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import httpx

from app.scripts import repair_mwx_genres_auto as job


def arguments(tmp_path):
    return SimpleNamespace(state=str(tmp_path / "state.json"), source=job.SOURCES[0],
                           write=True, batch_size=2, delay=1)


@pytest.mark.asyncio
async def test_pages_checkpoint_resume_and_completed_run(monkeypatch, tmp_path):
    args = arguments(tmp_path)
    calls = []

    async def rows(source, cursor, limit):
        return [(i, i + 100, "url") for i in range(cursor + 1, min(cursor + limit, 5) + 1)]

    async def process(source, row, write):
        calls.append(row[0])
        return {"status": "restored", "added": 2, "public_after": True}

    monkeypatch.setattr(job, "fetch_rows", rows)
    monkeypatch.setattr(job, "process_one", process)
    monkeypatch.setattr(job.asyncio, "sleep", AsyncMock())
    assert await job.run(args) == 0
    assert calls == [1, 2, 3, 4, 5]
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["added"] == 10
    assert state["cursors"][args.source] == 5
    assert await job.run(args) == 0
    assert calls == [1, 2, 3, 4, 5]
    args.write = False
    with pytest.raises(ValueError, match="mismatch"):
        await job.run(args)


@pytest.mark.asyncio
async def test_errors_stop_and_resume_retries_trigger(monkeypatch, tmp_path):
    args = arguments(tmp_path)
    monkeypatch.setattr(job.asyncio, "sleep", AsyncMock())

    async def rows(source, cursor, limit):
        return [(i, i, "url") for i in range(cursor + 1, min(cursor + limit, 6) + 1)]

    monkeypatch.setattr(job, "fetch_rows", rows)
    monkeypatch.setattr(job, "process_one", AsyncMock(side_effect=RuntimeError("not logged")))
    assert await job.run(args) == 2
    state = json.loads((tmp_path / "state.json").read_text())
    assert len(state["errors"]) == 5
    assert state["cursors"][args.source] == 4
    assert state["stopped"]["mapping_id"] == 5
    process = AsyncMock(return_value={"status": "restored", "added": 1})
    monkeypatch.setattr(job, "process_one", process)
    assert await job.run(args) == 0
    assert [call.args[1][0] for call in process.call_args_list] == [5, 6]


@pytest.mark.asyncio
async def test_visibility_change_rolls_back_before_commit(monkeypatch):
    db = SimpleNamespace(rollback=AsyncMock(), commit=AsyncMock())

    class Session:
        async def __aenter__(self):
            return db

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(job, "async_session", Session)
    provider = SimpleNamespace(catalog_metadata=AsyncMock(return_value=SimpleNamespace(snapshot={})))
    monkeypatch.setattr(job.chapter_provider_registry, "get", lambda source: provider)
    monkeypatch.setattr(job, "restore", AsyncMock(return_value={"public_after": False, "added": 3}))
    result = await job.process_one(job.SOURCES[0], (1, 2, "url"), True)
    assert result["status"] == "visibility_stop"
    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_rate_limit_stops_without_advancing_cursor(monkeypatch, tmp_path):
    args = arguments(tmp_path)
    response = httpx.Response(429, request=httpx.Request("GET", "https://example.test"))
    error = httpx.HTTPStatusError("rate limit", request=response.request, response=response)
    monkeypatch.setattr(job, "fetch_rows", AsyncMock(return_value=[(1, 100, "url")]))
    monkeypatch.setattr(job, "process_one", AsyncMock(side_effect=error))
    assert await job.run(args) == 2
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["stopped"]["http_status"] == 429
    assert state["cursors"] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 410])
async def test_missing_pages_are_recorded_without_stopping(monkeypatch, tmp_path, status):
    args = arguments(tmp_path)
    response = httpx.Response(status, request=httpx.Request("GET", "https://example.test"))
    error = httpx.HTTPStatusError("missing", request=response.request, response=response)

    async def rows(source, cursor, limit):
        return [(i, i, "url") for i in range(cursor + 1, min(cursor + limit, 25) + 1)]

    monkeypatch.setattr(job, "fetch_rows", rows)
    monkeypatch.setattr(job, "process_one", AsyncMock(side_effect=error))
    monkeypatch.setattr(job.asyncio, "sleep", AsyncMock())
    assert await job.run(args) == 0
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["cursors"][args.source] == 25
    assert len(state["errors"]) == 25
    assert "stopped" not in state
