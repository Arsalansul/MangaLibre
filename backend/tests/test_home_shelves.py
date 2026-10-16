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
    spec = home_shelves.ShelfSpec("test", 3, 3, 1, home_shelves.Title.rating)

    assert await home_shelves.build_shelf(db, spec) == [2, 4, 5]
    assert db.execute.await_count == 2
    for call in db.execute.await_args_list:
        compiled = str(call.args[0].compile(compile_kwargs={"literal_binds": True}))
        assert "source_releases" not in compiled
        assert "logical_chapters" not in compiled
        assert "LIMIT 18" in compiled


@pytest.mark.asyncio
async def test_refresh_keeps_old_cache_when_a_shelf_cannot_be_filled(monkeypatch):
    spec = home_shelves.ShelfSpec("test", 2, 4, 1, home_shelves.Title.rating)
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
        home_shelves.POPULAR.key: list(range(home_shelves.POPULAR.pool_size)),
        home_shelves.NEW.key: list(range(home_shelves.NEW.pool_size)),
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


def test_rotation_is_stable_and_keeps_ranked_leaders():
    spec = home_shelves.ShelfSpec("test", 6, 14, 2, home_shelves.Title.rating)
    pool = list(range(14))

    first = home_shelves.rotated_shelf_ids(spec, pool, bucket=3)
    repeated = home_shelves.rotated_shelf_ids(spec, pool, bucket=3)
    following = home_shelves.rotated_shelf_ids(spec, pool, bucket=4)

    assert first == repeated
    assert first[:2] == following[:2] == [0, 1]
    assert first[2:] != following[2:]
    assert len(first) == len(set(first)) == spec.display_size
    assert set(first) <= set(pool)


def test_popular_rotation_changes_the_hero_and_keeps_leaders_on_the_shelf():
    spec = home_shelves.ShelfSpec(
        "test", 6, 14, 2, home_shelves.Title.rating, rotating_lead=True
    )
    pool = list(range(14))

    first = home_shelves.rotated_shelf_ids(spec, pool, bucket=0)
    following = home_shelves.rotated_shelf_ids(spec, pool, bucket=1)

    assert first[0] != following[0]
    assert first[1:3] == following[1:3] == [0, 1]
    assert len(first) == len(set(first)) == spec.display_size


@pytest.mark.asyncio
async def test_cached_shelf_rotates_full_pool_then_applies_requested_limit(monkeypatch):
    spec = home_shelves.ShelfSpec("test", 6, 14, 2, home_shelves.Title.rating)
    pool = list(range(14))
    monkeypatch.setattr(
        home_shelves.catalog_cache,
        "get",
        AsyncMock(return_value=(True, pool)),
    )
    monkeypatch.setattr(home_shelves.time, "time", lambda: 3 * home_shelves.ROTATION_SECONDS)

    available, ids = await home_shelves.cached_shelf_ids(spec, 4)

    assert available is True
    assert ids == home_shelves.rotated_shelf_ids(spec, pool, bucket=3)[:4]


@pytest.mark.asyncio
async def test_cached_shelf_rejects_legacy_short_or_duplicate_pool(monkeypatch):
    spec = home_shelves.ShelfSpec("test", 4, 8, 1, home_shelves.Title.rating)
    cache_get = AsyncMock(side_effect=[
        (True, list(range(4))),
        (True, [0, 1, 2, 3, 4, 5, 6, 6]),
    ])
    monkeypatch.setattr(home_shelves.catalog_cache, "get", cache_get)

    assert await home_shelves.cached_shelf_ids(spec, 4) == (True, None)
    assert await home_shelves.cached_shelf_ids(spec, 4) == (True, None)
