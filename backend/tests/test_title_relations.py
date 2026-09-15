import pytest
import httpx
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import catalog
from app.api.catalog import _refresh_and_import_relations, get_related_titles
from app.models.models import Base, Title, TitleRelation
from app.services.sync_service import SyncService


@pytest.mark.asyncio
async def test_sync_stores_supported_relation_and_inverse() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        related = Title(mangadex_id="previous", title="Previous")
        db.add(related)
        await db.commit()
        await SyncService(db).sync_manga({
            "id": "current",
            "attributes": {"title": {"en": "Current"}},
            "relationships": [{"id": "previous", "type": "manga", "related": "prequel"}],
        })
        await db.commit()
        rows = (await db.execute(select(TitleRelation).order_by(TitleRelation.relation_type))).scalars().all()
        assert [(row.related_mangadex_id, row.relation_type) for row in rows] == [
            ("previous", "prequel"), ("current", "sequel")
        ]
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_related_endpoint_only_returns_local_titles_and_total() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        source = Title(mangadex_id="source", title="Source")
        local = Title(mangadex_id="local", title="Local", rating=8)
        db.add_all([source, local])
        await db.flush()
        db.add_all([
            TitleRelation(title_id=source.id, related_mangadex_id="local", relation_type="sequel"),
            TitleRelation(title_id=source.id, related_mangadex_id="missing", relation_type="prequel"),
        ])
        await db.commit()
        response = await get_related_titles(source.id, BackgroundTasks(), 8, db)
        assert response["total"] == 1
        assert response["items"][0]["title"].id == local.id
        assert response["items"][0]["relation_type"] == "sequel"
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_background_refresh_imports_missing_titles_for_followup_poll(monkeypatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with factory() as db:
        source = Title(mangadex_id="source", title="Source")
        db.add(source)
        await db.commit()
        source_id = source.id

        initial = await get_related_titles(source_id, BackgroundTasks(), 8, db)
        assert initial["items"] == []
        assert initial["refresh_pending"] is True

    payloads = {
        "source": {"data": {
            "id": "source", "attributes": {"title": {"en": "Source"}},
            "relationships": [{"id": "related", "type": "manga", "related": "sequel"}],
        }},
        "related": {"data": {
            "id": "related", "attributes": {"title": {"en": "Related"}}, "relationships": [],
        }},
    }
    monkeypatch.setattr(catalog, "background_session", factory)
    monkeypatch.setattr(catalog.mangadex_service, "get_manga_detail", AsyncMock(side_effect=lambda manga_id: payloads[manga_id]))

    @asynccontextmanager
    async def acquired_lock(*args, **kwargs):
        yield True

    monkeypatch.setattr(catalog.redis_lock_manager, "lock", acquired_lock)
    await _refresh_and_import_relations(source_id, "source")

    async with factory() as db:
        followup = await get_related_titles(source_id, BackgroundTasks(), 8, db)
        assert followup["refresh_pending"] is False
        assert followup["total"] == 1
        assert followup["items"][0]["title"].mangadex_id == "related"

    await engine.dispose()


@pytest.mark.asyncio
async def test_deleted_mangadex_target_becomes_terminal_and_stops_polling(monkeypatch) -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with factory() as db:
        source = Title(mangadex_id="source-deleted", title="Source")
        db.add(source)
        await db.commit()
        source_id = source.id

    source_payload = {"data": {
        "id": "source-deleted", "attributes": {"title": {"en": "Source"}},
        "relationships": [{"id": "gone", "type": "manga", "related": "sequel"}],
    }}
    gone_request = httpx.Request("GET", "https://api.mangadex.org/manga/gone")
    gone_response = httpx.Response(404, request=gone_request)

    async def detail(manga_id):
        if manga_id == "source-deleted":
            return source_payload
        raise httpx.HTTPStatusError("not found", request=gone_request, response=gone_response)

    monkeypatch.setattr(catalog, "background_session", factory)
    monkeypatch.setattr(catalog.mangadex_service, "get_manga_detail", AsyncMock(side_effect=detail))

    @asynccontextmanager
    async def acquired_lock(*args, **kwargs):
        yield True

    monkeypatch.setattr(catalog.redis_lock_manager, "lock", acquired_lock)
    await _refresh_and_import_relations(source_id, "source-deleted")

    async with factory() as db:
        response = await get_related_titles(source_id, BackgroundTasks(), 8, db)
        relation = await db.scalar(select(TitleRelation).where(TitleRelation.related_mangadex_id == "gone"))
        assert relation.target_unavailable is True
        assert response["items"] == []
        assert response["refresh_pending"] is False

    await engine.dispose()
