import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.users import register
from app.database.session import get_db
from app.main import app
from app.models.models import User, UserDocumentAcceptance
from app.services.legal_consents import CURRENT_DOCUMENT_VERSIONS
from app.schemas.schemas import UserCreate


def payload(**overrides):
    return UserCreate(**{
        "username": "reader",
        "email": "reader@example.com",
        "password": "correct horse",
        "terms_accepted": True,
        "privacy_accepted": True,
        **overrides,
    })


async def session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(User.__table__.create)
        await connection.run_sync(UserDocumentAcceptance.__table__.create)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_registration_with_both_confirmations_succeeds() -> None:
    engine, factory = await session_factory()
    try:
        async with factory() as db:
            user = await register(payload(), db)
            assert user.username == "reader"
            assert user.email == "reader@example.com"
            acceptances = (await db.execute(
                select(UserDocumentAcceptance.document_type, UserDocumentAcceptance.document_version)
            )).all()
            assert set(acceptances) == set(CURRENT_DOCUMENT_VERSIONS.items())
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"terms_accepted": False},
        {"privacy_accepted": False},
        {"terms_accepted": None},
        {"privacy_accepted": None},
    ],
)
async def test_registration_http_rejects_false_or_missing_confirmations(changes) -> None:
    request_payload = {
        "username": "reader",
        "email": "reader@example.com",
        "password": "correct horse",
        "terms_accepted": True,
        "privacy_accepted": True,
    }
    for key, value in changes.items():
        if value is None:
            request_payload.pop(key)
        else:
            request_payload[key] = value

    async def unused_db():
        yield None

    app.dependency_overrides[get_db] = unused_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/users/register", json=request_payload)
        assert response.status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("existing", "attempt", "detail"),
    [
        (payload(), payload(email="other@example.com"), "Имя пользователя уже занято"),
        (payload(), payload(username="other"), "Email уже зарегистрирован"),
    ],
)
async def test_registration_duplicates_keep_existing_errors(existing, attempt, detail) -> None:
    engine, factory = await session_factory()
    try:
        async with factory() as db:
            await register(existing, db)
            with pytest.raises(HTTPException) as error:
                await register(attempt, db)
            assert error.value.status_code == 400
            assert error.value.detail == detail
    finally:
        await engine.dispose()
