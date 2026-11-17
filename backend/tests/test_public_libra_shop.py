import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import wallet
from app.core.config import get_settings
from app.database.session import get_db
from app.models.models import AvatarFrame, Base, LibraPackage


async def database():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


def application(db):
    app = FastAPI()
    app.include_router(wallet.router, prefix="/api/wallet")

    async def session_override():
        yield db

    app.dependency_overrides[get_db] = session_override
    return app


@pytest.mark.asyncio
async def test_anonymous_catalogue_is_visible_while_checkout_stays_protected(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "LIBRA_PURCHASES_ENABLED", False)
    engine, db = await database()
    try:
        db.add_all([
            LibraPackage(slug="public", name_ru="Пакет Либр", name_en="Libra bundle", libra_amount=300, price_kopecks=9900, is_active=True),
            LibraPackage(slug="draft", name_ru="Черновик", name_en="Draft", libra_amount=500, price_kopecks=14900, is_active=False),
        ])
        await db.commit()

        async with AsyncClient(transport=ASGITransport(app=application(db)), base_url="http://test") as client:
            response = await client.get("/api/wallet/shop")
            assert response.status_code == 200
            assert response.json() == {
                "enabled": False,
                "test_mode": settings.ROBOKASSA_TEST_MODE,
                "packages": [{
                    "slug": "public",
                    "name_ru": "Пакет Либр",
                    "name_en": "Libra bundle",
                    "libra_amount": 300,
                    "price_kopecks": 9900,
                }],
            }
            assert (await client.post("/api/wallet/payments", json={"package_slug": "public"})).status_code == 401
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_anonymous_avatar_frame_catalogue_is_visible_while_actions_stay_protected():
    engine, db = await database()
    try:
        db.add_all([
            AvatarFrame(slug="public-frame", render_key="public-frame", render_version=1, name_ru="Рамка", name_en="Frame", description_ru="", description_en="", price=100, rarity="common", status="active", sort_order=1),
            AvatarFrame(slug="draft-frame", render_key="draft-frame", render_version=1, name_ru="Черновик", name_en="Draft", description_ru="", description_en="", price=200, rarity="rare", status="draft", sort_order=2),
        ])
        await db.commit()

        async with AsyncClient(transport=ASGITransport(app=application(db)), base_url="http://test") as client:
            response = await client.get("/api/wallet/avatar-frames")
            assert response.status_code == 200
            assert response.json()["balance"] == 0
            assert response.json()["active_frame"] is None
            assert [item["slug"] for item in response.json()["items"]] == ["public-frame"]
            assert response.json()["items"][0]["owned"] is False
            assert (await client.post("/api/wallet/avatar-frames/public-frame/purchase", json={"render_key": "public-frame", "render_version": 1, "asset_hash": None})).status_code == 401
            assert (await client.put("/api/wallet/avatar-frames/active", json={"slug": "public-frame"})).status_code == 401
    finally:
        await db.close()
        await engine.dispose()
