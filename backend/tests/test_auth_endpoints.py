import pytest
from fastapi import HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.users import login, refresh_token
from app.core.auth import get_current_user
from app.core.security import create_access_token, create_refresh_token, hash_password
from app.models.models import ConsentChallenge, RefreshSession, User, UserDocumentAcceptance
from app.schemas.schemas import RefreshTokenRequest
from app.services.legal_consents import add_missing_current_acceptances


async def _session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: User.__table__.create(sync_connection, checkfirst=True)
        )
        await connection.run_sync(
            lambda sync_connection: RefreshSession.__table__.create(sync_connection, checkfirst=True)
        )
        await connection.run_sync(
            lambda sync_connection: UserDocumentAcceptance.__table__.create(sync_connection, checkfirst=True)
        )
        await connection.run_sync(
            lambda sync_connection: ConsentChallenge.__table__.create(sync_connection, checkfirst=True)
        )
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _form(username: str, password: str) -> OAuth2PasswordRequestForm:
    return OAuth2PasswordRequestForm(username=username, password=password, scope="")


@pytest.mark.asyncio
async def test_login_issues_tokens_and_refresh_is_single_use() -> None:
    engine, factory = await _session_factory()
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password=hash_password("correct horse"))
            db.add(user)
            await db.flush()
            await add_missing_current_acceptances(db, user.id)
            await db.commit()
            first = await login(_form("reader", "correct horse"), db)
            rotated = await refresh_token(RefreshTokenRequest(refresh_token=first["refresh_token"]), db)
            assert rotated["access_token"] != first["access_token"]
            assert rotated["refresh_token"] != first["refresh_token"]
            with pytest.raises(HTTPException) as reused:
                await refresh_token(RefreshTokenRequest(refresh_token=first["refresh_token"]), db)
            assert reused.value.status_code == 401
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_login_does_not_disclose_unknown_disabled_or_wrong_password() -> None:
    engine, factory = await _session_factory()
    try:
        async with factory() as db:
            db.add_all([
                User(username="reader", email="reader@example.com", hashed_password=hash_password("correct horse")),
                User(username="disabled", email="disabled@example.com", hashed_password=hash_password("correct horse"), is_active=False),
            ])
            await db.commit()
            errors = []
            for form in (
                _form("missing", "correct horse"),
                _form("reader", "wrong password"),
                _form("disabled", "correct horse"),
            ):
                with pytest.raises(HTTPException) as error:
                    await login(form, db)
                errors.append((error.value.status_code, error.value.detail))
            assert errors[0] == errors[1] == errors[2]
            assert errors[0][0] == 401
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_access_token_required_and_disabled_user_rejected() -> None:
    engine, factory = await _session_factory()
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password=hash_password("correct horse"), is_active=False)
            db.add(user)
            await db.commit()
            with pytest.raises(HTTPException) as disabled:
                await get_current_user(create_access_token(str(user.id)), db)
            assert disabled.value.status_code == 401
            with pytest.raises(HTTPException) as wrong_type:
                await get_current_user(create_refresh_token(str(user.id)), db)
            assert wrong_type.value.status_code == 401
    finally:
        await engine.dispose()
