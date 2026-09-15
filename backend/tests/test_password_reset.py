import hashlib
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.api import users
from app.core.auth import get_current_user
from app.core.security import create_access_token, hash_password, token_identifier_hash, verify_password
from app.models.models import PasswordResetToken, RefreshSession, User
from app.schemas.schemas import PasswordResetConfirm, PasswordResetRequest
from app.services.transactional_email import ResendEmailSender


async def _session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        for table in (User.__table__, RefreshSession.__table__, PasswordResetToken.__table__):
            await connection.run_sync(lambda sync_connection, table=table: table.create(sync_connection, checkfirst=True))
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _request() -> Request:
    return Request({"type": "http", "client": ("203.0.113.20", 1234), "headers": []})


@pytest.mark.asyncio
async def test_request_is_generic_and_enqueues_reset_for_known_email(monkeypatch) -> None:
    engine, factory = await _session_factory()
    settings = SimpleNamespace(
        mail_enabled=True,
        site_origin="https://manga.example",
        PASSWORD_RESET_RATE_LIMIT=5,
        PASSWORD_RESET_RATE_WINDOW_SECONDS=3600,
        PASSWORD_RESET_EXPIRE_MINUTES=30,
    )

    async def allowed(*args, **kwargs):
        return True

    delivered = []

    async def deliver(email, url):
        delivered.append((email, url))
        return True

    monkeypatch.setattr(users, "get_settings", lambda: settings)
    monkeypatch.setattr(users.rate_limiter, "hit", allowed)
    monkeypatch.setattr(users, "deliver_password_reset", deliver)
    try:
        async with factory() as db:
            db.add(User(username="reader", email="reader@example.com", hashed_password=hash_password("old password")))
            await db.commit()
            known_tasks = BackgroundTasks()
            known = await users.request_password_reset(
                PasswordResetRequest(email="reader@example.com"), _request(), known_tasks, db
            )
            unknown_tasks = BackgroundTasks()
            unknown = await users.request_password_reset(
                PasswordResetRequest(email="missing@example.com"), _request(), unknown_tasks, db
            )
            assert known == unknown
            assert len(known_tasks.tasks) == 1
            assert len(unknown_tasks.tasks) == 0
            await known_tasks()
            assert delivered[0][0] == "reader@example.com"
            assert delivered[0][1].startswith("https://manga.example/reset-password?token=")
            assert "reader@example.com" not in delivered[0][1]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_confirm_is_single_use_changes_password_and_revokes_sessions() -> None:
    engine, factory = await _session_factory()
    raw_token = "a" * 43
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password=hash_password("old password"))
            db.add(user)
            await db.flush()
            old_access_token = create_access_token(str(user.id))
            db.add_all([
                PasswordResetToken(
                    user_id=user.id,
                    token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
                ),
                RefreshSession(
                    user_id=user.id,
                    token_hash=token_identifier_hash("session-id"),
                    expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                ),
            ])
            await db.commit()

            await users.confirm_password_reset(
                PasswordResetConfirm(token=raw_token, password="new password"), db
            )
            await db.refresh(user)
            assert verify_password("new password", user.hashed_password)
            session = (await db.execute(select(RefreshSession))).scalar_one()
            assert session.revoked_at is not None
            with pytest.raises(HTTPException) as old_access:
                await get_current_user(old_access_token, db)
            assert old_access.value.status_code == 401

            with pytest.raises(HTTPException) as reused:
                await users.confirm_password_reset(
                    PasswordResetConfirm(token=raw_token, password="another password"), db
                )
            assert reused.value.status_code == 400
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_expired_reset_token_is_rejected() -> None:
    engine, factory = await _session_factory()
    raw_token = "b" * 43
    try:
        async with factory() as db:
            user = User(username="reader", email="reader@example.com", hashed_password=hash_password("old password"))
            db.add(user)
            await db.flush()
            db.add(PasswordResetToken(
                user_id=user.id,
                token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            ))
            await db.commit()
            with pytest.raises(HTTPException) as expired:
                await users.confirm_password_reset(
                    PasswordResetConfirm(token=raw_token, password="new password"), db
                )
            assert expired.value.status_code == 400
            await db.refresh(user)
            assert verify_password("old password", user.hashed_password)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_resend_sender_uses_bearer_token_and_both_bodies() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "email-id"})

    sender = ResendEmailSender("re_secret", "MangaLibre <onboarding@resend.dev>")
    await sender._client.aclose()
    sender._client = httpx.AsyncClient(
        base_url="https://api.resend.com",
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer re_secret"},
    )
    try:
        assert await sender.send_password_reset("reader@example.com", "https://manga.example/reset-password?token=secret")
        assert seen[0].url.path == "/emails"
        assert seen[0].headers["authorization"] == "Bearer re_secret"
        payload = json.loads(seen[0].content)
        assert payload["to"] == ["reader@example.com"]
        assert "html" in payload and "text" in payload
    finally:
        await sender.close()
