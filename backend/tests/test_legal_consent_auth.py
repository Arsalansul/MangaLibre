from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, create_refresh_token, hash_password, token_identifier_hash
from app.database.session import get_db
from app.main import app
from app.models.models import ConsentChallenge, RefreshSession, User, UserDocumentAcceptance
from app.services.legal_consents import CURRENT_DOCUMENT_VERSIONS


async def auth_database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(User.__table__.create)
        await connection.run_sync(UserDocumentAcceptance.__table__.create)
        await connection.run_sync(ConsentChallenge.__table__.create)
        await connection.run_sync(RefreshSession.__table__.create)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def create_legacy_user(factory) -> User:
    async with factory() as db:
        user = User(
            username="legacy-reader",
            email="legacy@example.com",
            hashed_password=hash_password("correct horse"),
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


@pytest.mark.asyncio
async def test_legacy_login_requires_consent_before_issuing_a_session() -> None:
    engine, factory = await auth_database()
    user = await create_legacy_user(factory)
    pre_consent_access = create_access_token(str(user.id), session_version=0)

    async def test_db():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post(
                "/api/users/login",
                data={"username": "legacy-reader", "password": "correct horse"},
            )
            assert login.status_code == 428
            detail = login.json()["detail"]
            assert detail["code"] == "document_acceptance_required"
            assert detail["documents"] == CURRENT_DOCUMENT_VERSIONS
            consent_token = detail["consent_token"]

            rejected = await client.post("/api/users/consent", json={
                "consent_token": consent_token,
                "terms_accepted": False,
                "privacy_accepted": True,
            })
            assert rejected.status_code == 422

            accepted = await client.post("/api/users/consent", json={
                "consent_token": consent_token,
                "terms_accepted": True,
                "privacy_accepted": True,
            })
            assert accepted.status_code == 200
            assert accepted.json()["access_token"]
            assert accepted.json()["refresh_token"]

            stale_access = await client.get(
                "/api/users/me",
                headers={"Authorization": f"Bearer {pre_consent_access}"},
            )
            assert stale_access.status_code == 401

            replay = await client.post("/api/users/consent", json={
                "consent_token": consent_token,
                "terms_accepted": True,
                "privacy_accepted": True,
            })
            assert replay.status_code == 401

            normal_login = await client.post(
                "/api/users/login",
                data={"username": "legacy-reader", "password": "correct horse"},
            )
            assert normal_login.status_code == 200

        async with factory() as db:
            rows = (await db.execute(
                select(UserDocumentAcceptance.document_type, UserDocumentAcceptance.document_version)
            )).all()
            assert set(rows) == set(CURRENT_DOCUMENT_VERSIONS.items())
            assert (await db.scalar(select(func.count()).select_from(RefreshSession))) == 2
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_existing_tokens_cannot_bypass_missing_consent() -> None:
    engine, factory = await auth_database()
    user = await create_legacy_user(factory)
    jti = "legacy-refresh-session"
    refresh_token = create_refresh_token(str(user.id), jti=jti)
    async with factory() as db:
        db.add(RefreshSession(
            user_id=user.id,
            token_hash=token_identifier_hash(jti),
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        ))
        await db.commit()

    async def test_db():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            me = await client.get(
                "/api/users/me",
                headers={"Authorization": f"Bearer {create_access_token(str(user.id))}"},
            )
            assert me.status_code == 401

            refreshed = await client.post(
                "/api/users/refresh",
                json={"refresh_token": refresh_token},
            )
            assert refreshed.status_code == 401
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()
