from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from contextlib import asynccontextmanager

import pytest

from app.services import home_shelves


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


@pytest.mark.asyncio
async def test_builder_reads_shelf_sized_batches_until_full():
    db = MagicMock()
    db.execute = AsyncMock(side_effect=[
        _Rows([(1, {}), (2, {"ru": 1}), (3, {})]),
        _Rows([(4, {"en": 2}), (5, {"ru": 3}), (6, {})]),
    ])
    spec = home_shelves.ShelfSpec("test", 3, home_shelves.Title.rating)

    assert await home_shelves.build_shelf(db, spec) == [2, 4, 5]
    assert db.execute.await_count == 2
    for call in db.execute.await_args_list:
        compiled = str(call.args[0].compile(compile_kwargs={"literal_binds": True}))
        assert "source_releases" not in compiled
        assert "logical_chapters" not in compiled
        assert "LIMIT 3" in compiled


@pytest.mark.asyncio
async def test_refresh_keeps_old_cache_when_a_shelf_cannot_be_filled(monkeypatch):
    spec = home_shelves.ShelfSpec("test", 2, home_shelves.Title.rating)
    monkeypatch.setattr(home_shelves, "SHELVES", (spec,))
    monkeypatch.setattr(home_shelves, "build_shelf", AsyncMock(return_value=[1]))
    cache_set = AsyncMock()
    monkeypatch.setattr(home_shelves.catalog_cache, "set", cache_set)

    report = await home_shelves.refresh_home_shelves(SimpleNamespace())

    assert report == {"test": 1}
    cache_set.assert_not_awaited()


@pytest.mark.asyncio
async def test_second_on_demand_warmup_stops_when_both_shelves_are_cached(monkeypatch):
    values = {
        home_shelves.POPULAR.key: list(range(home_shelves.POPULAR.size)),
        home_shelves.NEW.key: list(range(home_shelves.NEW.size)),
    }

    async def cache_get(key):
        return True, values[key]

    @asynccontextmanager
    async def lock(*_args, **_kwargs):
        yield True

    monkeypatch.setattr(home_shelves.catalog_cache, "get", cache_get)
    monkeypatch.setattr(home_shelves.redis_lock_manager, "lock", lock)
    monkeypatch.setattr(
        home_shelves,
        "background_session",
        MagicMock(side_effect=AssertionError("a filled cache must not open the database")),
    )

    await home_shelves.warm_home_shelves()
