from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import external_accounts as api
from app.core.config import Settings
from app.models.models import ExternalAccount, ExternalLinkAttempt, User


async def _database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        for table in (User.__table__, ExternalAccount.__table__, ExternalLinkAttempt.__table__):
            await connection.run_sync(lambda conn, selected=table: selected.create(conn, checkfirst=True))
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _settings(**overrides):
    return Settings(
        DATABASE_URL="sqlite+aiosqlite://",
        TELEGRAM_BOT_TOKEN="token",
        TELEGRAM_BOT_USERNAME="mangalibre_bot",
        TELEGRAM_WEBHOOK_URL="https://example.org/api/external-accounts/telegram/webhook",
        TELEGRAM_WEBHOOK_SECRET="webhook-secret",
        **overrides,
    )


@pytest.mark.asyncio
async def test_telegram_link_is_single_use_and_creates_verified_identity(monkeypatch):
    engine, factory = await _database()
    sent = []
    monkeypatch.setattr(api, "get_settings", _settings)

    async def capture(chat_id, text):
        sent.append((chat_id, text))

    monkeypatch.setattr(api.external_identity, "send_telegram_link_result", capture)
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password="unused")
            db.add(user)
            await db.commit()
            await db.refresh(user)
            started = await api.start_telegram_link(user, db)
            token = started.url.rsplit("=", 1)[1]
            payload = {
                "message": {
                    "text": f"/start {token}",
                    "chat": {"id": 42, "type": "private"},
                    "from": {"id": 42, "username": "reader_vk", "first_name": "Иван"},
                }
            }
            await api.telegram_webhook(payload, "webhook-secret", db)
            account = await db.scalar(select(ExternalAccount))
            assert account is not None
            assert (account.provider, account.external_user_id, account.username) == ("telegram", "42", "reader_vk")

            await api.telegram_webhook(payload, "webhook-secret", db)
            assert len((await db.scalars(select(ExternalAccount))).all()) == 1
            assert "устарела" in sent[-1][1]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_telegram_webhook_rejects_wrong_secret(monkeypatch):
    engine, factory = await _database()
    monkeypatch.setattr(api, "get_settings", _settings)
    try:
        async with factory() as db:
            with pytest.raises(HTTPException) as error:
                await api.telegram_webhook({}, "wrong", db)
            assert error.value.status_code == 403
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_one_external_identity_cannot_belong_to_two_users():
    engine, factory = await _database()
    try:
        async with factory() as db:
            first = User(username="first", email="first@example.com", hashed_password="unused")
            second = User(username="second", email="second@example.com", hashed_password="unused")
            db.add_all([first, second])
            await db.commit()
            await api._replace_account(
                db, user_id=first.id, provider="vk", external_user_id="101", username=None, display_name="First"
            )
            await db.commit()
            with pytest.raises(HTTPException) as error:
                await api._replace_account(
                    db, user_id=second.id, provider="vk", external_user_id="101", username=None, display_name="Second"
                )
            assert error.value.status_code == 409
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_vk_start_uses_pkce_and_persists_short_lived_attempt(monkeypatch):
    engine, factory = await _database()
    monkeypatch.setattr(api, "get_settings", lambda: _settings(
        VK_ID_CLIENT_ID="12345",
        VK_ID_REDIRECT_URI="https://example.org/api/external-accounts/vk/callback",
    ))
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password="unused")
            db.add(user)
            await db.commit()
            result = await api.start_vk_link(user, db)
            assert "code_challenge=" in result.url
            assert "code_challenge_method=s256" in result.url
            attempt = await db.scalar(select(ExternalLinkAttempt).where(ExternalLinkAttempt.provider == "vk"))
            assert attempt is not None and attempt.code_verifier
            assert attempt.used_at is None
            assert attempt.expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
    finally:
        await engine.dispose()
