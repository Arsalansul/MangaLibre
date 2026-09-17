import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, MwxCatalogCursor
from app.services import mwx_catalog
from app.vendor.mwx.engine import EmptyCatalogPage


class FakeRegistry:
    def __init__(self, provider):
        self.provider = provider

    def keys(self):
        return ("mwx-test",)

    def get(self, key):
        assert key == "mwx-test"
        return self.provider


class EmptyProvider:
    async def get_catalog(self, **kwargs):
        raise EmptyCatalogPage("empty")


class CatalogProvider:
    async def get_catalog(self, **kwargs):
        return [{"link": "https://example.test/title", "title": "Title", "cover": None}]


async def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_progressed_cursor_is_exhausted_after_two_empty_runs(monkeypatch):
    engine, sessions = await factory()
    monkeypatch.setattr(mwx_catalog, "chapter_provider_registry", FakeRegistry(EmptyProvider()))
    monkeypatch.setattr(mwx_catalog, "is_mwx", lambda provider: True)
    async with sessions() as db:
        db.add(MwxCatalogCursor(source_key="mwx-test", next_page=10))
        await db.commit()
        first = await mwx_catalog.discover_mwx_catalog(db)
        second = await mwx_catalog.discover_mwx_catalog(db)
        third = await mwx_catalog.discover_mwx_catalog(db)
        cursor = await db.get(MwxCatalogCursor, "mwx-test")

    assert first["sources_exhausted"] == []
    assert second["sources_exhausted"] == ["mwx-test"]
    assert third["sources_skipped"] == ["mwx-test"]
    assert cursor.next_page == 10
    assert cursor.empty_attempts == 2
    assert cursor.exhausted is True
    await engine.dispose()


@pytest.mark.asyncio
async def test_success_resets_empty_attempts_and_advances_cursor(monkeypatch):
    engine, sessions = await factory()
    monkeypatch.setattr(mwx_catalog, "chapter_provider_registry", FakeRegistry(CatalogProvider()))
    monkeypatch.setattr(mwx_catalog, "is_mwx", lambda provider: True)
    async with sessions() as db:
        db.add(MwxCatalogCursor(source_key="mwx-test", next_page=10, empty_attempts=1))
        await db.commit()
        report = await mwx_catalog.discover_mwx_catalog(db, pages_per_source=3)
        cursor = await db.get(MwxCatalogCursor, "mwx-test")

    assert report["discovered"] == 1
    assert cursor.next_page == 13
    assert cursor.empty_attempts == 0
    assert cursor.exhausted is False
    await engine.dispose()


@pytest.mark.asyncio
async def test_empty_first_page_remains_a_parser_failure(monkeypatch):
    engine, sessions = await factory()
    monkeypatch.setattr(mwx_catalog, "chapter_provider_registry", FakeRegistry(EmptyProvider()))
    monkeypatch.setattr(mwx_catalog, "is_mwx", lambda provider: True)
    async with sessions() as db:
        await mwx_catalog.discover_mwx_catalog(db)
        await mwx_catalog.discover_mwx_catalog(db)
        cursor = await db.get(MwxCatalogCursor, "mwx-test")

    assert cursor.next_page == 1
    assert cursor.empty_attempts == 0
    assert cursor.exhausted is False
    await engine.dispose()
