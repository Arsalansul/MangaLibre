from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.api import catalog
from app.api.catalog import (
    get_new,
    get_popular,
    get_sitemap_title_count,
    get_sitemap_titles,
)


class _Rows:
    def __init__(self, scalar=0):
        self._scalar = scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: [])

    def all(self):
        return []

    def scalar(self):
        return self._scalar


def _compiled(statement):
    return statement.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"render_postcompile": True},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", [get_popular, get_new])
async def test_home_shelf_cache_miss_uses_old_bounded_query(endpoint, monkeypatch):
    db = MagicMock()
    db.execute = AsyncMock(return_value=_Rows())
    background_tasks = MagicMock()
    monkeypatch.setattr(catalog, "cached_shelf_ids", AsyncMock(return_value=(True, None)))

    result = await endpoint(background_tasks=background_tasks, limit=8, db=db)

    assert result == {"total": 0, "items": []}
    compiled = _compiled(db.execute.await_args.args[0])
    query = str(compiled)
    assert "CAST(titles.chapter_counts_by_language" not in query
    assert "source_releases" not in query
    assert "logical_chapters" not in query
    assert "titles.cover_image IS NOT NULL" in query
    assert "LIMIT" in query
    background_tasks.add_task.assert_called_once_with(catalog.warm_home_shelves)


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", [get_popular, get_new])
async def test_home_shelf_cache_hit_loads_only_cached_ids(endpoint, monkeypatch):
    db = MagicMock()
    db.execute = AsyncMock(return_value=_Rows())
    background_tasks = MagicMock()
    monkeypatch.setattr(catalog, "cached_shelf_ids", AsyncMock(return_value=(True, [7, 3])))

    await endpoint(background_tasks=background_tasks, limit=2, db=db)

    query = str(_compiled(db.execute.await_args.args[0]))
    assert "titles.id IN" in query
    assert "ORDER BY" not in query
    assert "CAST(titles.chapter_counts_by_language" not in query
    background_tasks.add_task.assert_not_called()


@pytest.mark.asyncio
async def test_redis_outage_does_not_schedule_repeated_warmups(monkeypatch):
    db = MagicMock()
    db.execute = AsyncMock(return_value=_Rows())
    background_tasks = MagicMock()
    monkeypatch.setattr(catalog, "cached_shelf_ids", AsyncMock(return_value=(False, None)))

    await get_popular(background_tasks=background_tasks, limit=10, db=db)

    background_tasks.add_task.assert_not_called()


@pytest.mark.asyncio
async def test_sitemap_emits_only_readable_titles_without_requiring_a_cover():
    db = MagicMock()
    db.execute = AsyncMock(return_value=_Rows())

    result = await get_sitemap_titles(offset=0, limit=100, db=db)

    assert result == []
    compiled = _compiled(db.execute.await_args.args[0])
    query = str(compiled)
    assert "CAST(titles.chapter_counts_by_language AS VARCHAR)" in query
    assert "source_releases" not in query
    assert "logical_chapters" not in query
    assert "cover_image" not in query
    assert "LIMIT" in query


@pytest.mark.asyncio
async def test_sitemap_count_uses_the_same_readability_policy(monkeypatch):
    db = MagicMock()
    db.execute = AsyncMock(return_value=_Rows(scalar=7))

    async def compute_without_redis(_key, _ttl, compute):
        return await compute()

    monkeypatch.setattr(catalog.catalog_cache, "get_or_compute", compute_without_redis)

    result = await get_sitemap_title_count(db=db)

    assert result == {"total": 7}
    query = str(_compiled(db.execute.await_args.args[0]))
    assert "CAST(titles.chapter_counts_by_language AS VARCHAR)" in query
    assert "source_releases" not in query
    assert "logical_chapters" not in query
    assert "cover_image" not in query
