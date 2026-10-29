import pytest
from types import SimpleNamespace
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import admin
from app.core.auth import get_current_user
from app.database.session import get_db
from app.models.models import Base, LibraPackageAudit, User


async def database():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    return engine, db


def application(db, user=None):
    app = FastAPI()
    app.include_router(admin.router, prefix="/api/admin")

    async def session_override():
        yield db

    app.dependency_overrides[get_db] = session_override
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return app


def package(slug="supporter"):
    return {
        "slug": slug, "name_ru": "Пакет 500 Либр", "name_en": "500 Libra bundle",
        "libra_amount": 500, "price_kopecks": 14900, "sort_order": 40,
    }


@pytest.mark.asyncio
async def test_anonymous_and_non_admin_cannot_read_catalogue():
    engine, db = await database()
    try:
        async with AsyncClient(transport=ASGITransport(app=application(db)), base_url="http://test") as client:
            assert (await client.get("/api/admin/libra-packages")).status_code == 401
        reader = User(username="reader", email="reader@example.com", hashed_password="x", is_admin=False)
        db.add(reader); await db.commit()
        async with AsyncClient(transport=ASGITransport(app=application(db, reader)), base_url="http://test") as client:
            assert (await client.get("/api/admin/libra-packages")).status_code == 403
    finally:
        await db.close(); await engine.dispose()


@pytest.mark.asyncio
async def test_admin_create_update_audits_and_rejects_stale_or_slug_change():
    engine, db = await database()
    try:
        owner = User(username="owner", email="owner@example.com", hashed_password="x", is_admin=True)
        db.add(owner); await db.commit(); await db.refresh(owner)
        principal = SimpleNamespace(id=owner.id, is_admin=True)
        async with AsyncClient(transport=ASGITransport(app=application(db, principal)), base_url="http://test") as client:
            created = await client.post("/api/admin/libra-packages", json=package())
            assert created.status_code == 201
            assert created.json()["version"] == 1 and created.json()["is_active"] is False

            update = package(); update.pop("slug"); update.update({"version": 1, "is_active": True})
            changed = await client.put("/api/admin/libra-packages/supporter", json=update)
            assert changed.status_code == 200
            assert changed.json()["version"] == 2 and changed.json()["is_active"] is True

            stale = await client.put("/api/admin/libra-packages/supporter", json=update)
            assert stale.status_code == 409

            update["slug"] = "renamed"
            assert (await client.put("/api/admin/libra-packages/supporter", json=update)).status_code == 422

        audits = (await db.scalars(select(LibraPackageAudit).order_by(LibraPackageAudit.id))).all()
        assert [row.action for row in audits] == ["create", "update"]
        assert audits[0].before is None
        assert audits[1].before["version"] == 1
        assert audits[1].after["version"] == 2
        assert audits[1].admin_id == principal.id
    finally:
        await db.close(); await engine.dispose()


@pytest.mark.asyncio
async def test_admin_validation_rejects_bad_money_and_blank_name():
    engine, db = await database()
    try:
        owner = User(username="owner2", email="owner2@example.com", hashed_password="x", is_admin=True)
        db.add(owner); await db.commit()
        async with AsyncClient(transport=ASGITransport(app=application(db, owner)), base_url="http://test") as client:
            payload = package("bad"); payload.update({"price_kopecks": 0, "name_ru": "   "})
            assert (await client.post("/api/admin/libra-packages", json=payload)).status_code == 422
            payload = package("unsafe"); payload["name_ru"] = "Пакет\nиз чека"
            assert (await client.post("/api/admin/libra-packages", json=payload)).status_code == 422
            payload = package("published"); payload["is_active"] = True
            assert (await client.post("/api/admin/libra-packages", json=payload)).status_code == 422
    finally:
        await db.close(); await engine.dispose()
