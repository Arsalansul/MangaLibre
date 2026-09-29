"""Verified Telegram and VK identities attached to a MangaLibre account."""
from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.config import get_settings
from app.database.session import get_db
from app.models.models import ExternalAccount, ExternalLinkAttempt, User
from app.schemas.schemas import ExternalAccountsResponse, ExternalAccountResponse, ExternalLinkStartResponse
from app.services import external_identity

router = APIRouter()


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _profile_redirect(status: str) -> RedirectResponse:
    settings = get_settings()
    return RedirectResponse(f"{settings.site_origin}/profile?external={status}" if settings.site_origin else f"/profile?external={status}")


async def _replace_account(
    db: AsyncSession,
    *,
    user_id: int,
    provider: str,
    external_user_id: str,
    username: str | None,
    display_name: str | None,
) -> None:
    claimed = await db.scalar(select(ExternalAccount).where(
        ExternalAccount.provider == provider,
        ExternalAccount.external_user_id == external_user_id,
    ))
    if claimed is not None and claimed.user_id != user_id:
        raise HTTPException(409, detail="Этот внешний аккаунт уже привязан к другому пользователю")
    account = await db.scalar(select(ExternalAccount).where(
        ExternalAccount.user_id == user_id,
        ExternalAccount.provider == provider,
    ))
    if account is None:
        account = ExternalAccount(user_id=user_id, provider=provider, external_user_id=external_user_id)
        db.add(account)
    account.external_user_id = external_user_id
    account.username = username
    account.display_name = display_name


@router.get("/", response_model=ExternalAccountsResponse)
async def list_external_accounts(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    accounts = (await db.scalars(
        select(ExternalAccount).where(ExternalAccount.user_id == current_user.id).order_by(ExternalAccount.provider)
    )).all()
    return ExternalAccountsResponse(
        accounts=[ExternalAccountResponse(
            provider=item.provider,
            username=item.username,
            display_name=item.display_name,
            connected_at=item.created_at,
        ) for item in accounts],
        telegram_enabled=settings.telegram_linking_enabled,
        vk_enabled=settings.vk_linking_enabled,
    )


@router.post("/telegram/start", response_model=ExternalLinkStartResponse)
async def start_telegram_link(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not settings.telegram_linking_enabled:
        raise HTTPException(503, detail="Привязка Telegram пока не настроена")
    raw_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.EXTERNAL_LINK_EXPIRE_MINUTES)
    await db.execute(delete(ExternalLinkAttempt).where(
        ExternalLinkAttempt.user_id == current_user.id,
        ExternalLinkAttempt.provider == "telegram",
    ))
    db.add(ExternalLinkAttempt(
        user_id=current_user.id,
        provider="telegram",
        token_hash=_hash(raw_token),
        expires_at=expires_at,
    ))
    await db.commit()
    return ExternalLinkStartResponse(
        url=f"https://t.me/{settings.TELEGRAM_BOT_USERNAME.lstrip('@')}?start={raw_token}",
        expires_at=expires_at,
    )


@router.post("/telegram/webhook")
async def telegram_webhook(
    payload: dict,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not settings.telegram_linking_enabled or not secrets.compare_digest(
        x_telegram_bot_api_secret_token or "", settings.TELEGRAM_WEBHOOK_SECRET
    ):
        raise HTTPException(403, detail="Forbidden")
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, dict) or message.get("chat", {}).get("type") != "private":
        return {"ok": True}
    text = str(message.get("text") or "")
    if not text.startswith("/start "):
        return {"ok": True}
    raw_token = text.split(maxsplit=1)[1].strip()
    attempt = await db.scalar(select(ExternalLinkAttempt).where(
        ExternalLinkAttempt.provider == "telegram",
        ExternalLinkAttempt.token_hash == _hash(raw_token),
    ).with_for_update())
    now = datetime.now(timezone.utc)
    chat_id = message.get("chat", {}).get("id")
    sender = message.get("from") if isinstance(message.get("from"), dict) else {}
    if attempt is None or attempt.used_at is not None or _aware(attempt.expires_at) <= now or not chat_id:
        if chat_id:
            await external_identity.send_telegram_link_result(chat_id, "Ссылка устарела. Создайте новую в профиле MangaLibre.")
        return {"ok": True}
    attempt.used_at = now
    display_name = " ".join(filter(None, [sender.get("first_name"), sender.get("last_name")])) or None
    await _replace_account(
        db,
        user_id=attempt.user_id,
        provider="telegram",
        external_user_id=str(sender.get("id") or chat_id),
        username=sender.get("username"),
        display_name=display_name,
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        await external_identity.send_telegram_link_result(chat_id, "Этот Telegram уже привязан к другому аккаунту MangaLibre.")
        return {"ok": True}
    await external_identity.send_telegram_link_result(chat_id, "Telegram успешно привязан к MangaLibre. Можно вернуться на сайт.")
    return {"ok": True}


@router.post("/vk/start", response_model=ExternalLinkStartResponse)
async def start_vk_link(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not settings.vk_linking_enabled:
        raise HTTPException(503, detail="Привязка VK пока не настроена")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.EXTERNAL_LINK_EXPIRE_MINUTES)
    await db.execute(delete(ExternalLinkAttempt).where(
        ExternalLinkAttempt.user_id == current_user.id,
        ExternalLinkAttempt.provider == "vk",
    ))
    db.add(ExternalLinkAttempt(
        user_id=current_user.id,
        provider="vk",
        token_hash=_hash(state),
        code_verifier=verifier,
        expires_at=expires_at,
    ))
    await db.commit()
    query = urlencode({
        "response_type": "code",
        "client_id": settings.VK_ID_CLIENT_ID,
        "redirect_uri": settings.VK_ID_REDIRECT_URI,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "s256",
    })
    return ExternalLinkStartResponse(url=f"{settings.VK_ID_BASE_URL.rstrip('/')}/authorize?{query}", expires_at=expires_at)


@router.get("/vk/callback")
async def vk_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    device_id: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    if not settings.vk_linking_enabled or error or not code or not state or not device_id:
        return _profile_redirect("vk-error")
    attempt = await db.scalar(select(ExternalLinkAttempt).where(
        ExternalLinkAttempt.provider == "vk",
        ExternalLinkAttempt.token_hash == _hash(state),
    ))
    if attempt is None or attempt.used_at is not None or _aware(attempt.expires_at) <= datetime.now(timezone.utc) or not attempt.code_verifier:
        return _profile_redirect("vk-expired")
    try:
        token = await external_identity.exchange_vk_code(
            code=code, device_id=device_id, state=state, code_verifier=attempt.code_verifier
        )
        if token.get("state") != state:
            raise ValueError("VK ID state mismatch")
        vk_user = await external_identity.fetch_vk_user(token["access_token"])
        external_id = vk_user.get("user_id") or token.get("user_id")
        if external_id is None:
            raise ValueError("VK ID response has no user id")
    except (httpx.HTTPError, ValueError, KeyError):
        return _profile_redirect("vk-error")
    locked = await db.scalar(select(ExternalLinkAttempt).where(
        ExternalLinkAttempt.id == attempt.id,
        ExternalLinkAttempt.used_at.is_(None),
    ).with_for_update())
    if locked is None:
        return _profile_redirect("vk-expired")
    locked.used_at = datetime.now(timezone.utc)
    display_name = " ".join(filter(None, [vk_user.get("first_name"), vk_user.get("last_name")])) or None
    try:
        await _replace_account(
            db,
            user_id=locked.user_id,
            provider="vk",
            external_user_id=str(external_id),
            username=None,
            display_name=display_name,
        )
        await db.commit()
    except (HTTPException, IntegrityError):
        await db.rollback()
        return _profile_redirect("vk-conflict")
    return _profile_redirect("vk-success")


@router.delete("/{provider}", status_code=204)
async def unlink_external_account(
    provider: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if provider not in {"telegram", "vk"}:
        raise HTTPException(404, detail="Неизвестный способ привязки")
    account = await db.scalar(select(ExternalAccount).where(
        ExternalAccount.user_id == current_user.id,
        ExternalAccount.provider == provider,
    ))
    if account is not None:
        await db.delete(account)
        await db.commit()
