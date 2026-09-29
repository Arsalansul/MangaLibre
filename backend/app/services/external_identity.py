"""Small outbound clients used only while linking external identities."""
from __future__ import annotations

import httpx

from app.core.config import get_settings

_client: httpx.AsyncClient | None = None


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        settings = get_settings()
        _client = httpx.AsyncClient(timeout=settings.TELEGRAM_TIMEOUT_SECONDS)
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def register_telegram_webhook() -> bool:
    """Point the existing bot at this deployment when linking is configured."""
    settings = get_settings()
    if not settings.telegram_linking_enabled:
        return False
    client = await _get_client()
    response = await client.post(
        f"{settings.TELEGRAM_API_BASE_URL.rstrip('/')}/bot{settings.TELEGRAM_BOT_TOKEN}/setWebhook",
        json={
            "url": settings.TELEGRAM_WEBHOOK_URL,
            "secret_token": settings.TELEGRAM_WEBHOOK_SECRET,
            "allowed_updates": ["message"],
            "drop_pending_updates": False,
        },
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram refused setWebhook: {payload}")
    return True


async def send_telegram_link_result(chat_id: int, text: str) -> None:
    settings = get_settings()
    if not settings.TELEGRAM_BOT_TOKEN:
        return
    client = await _get_client()
    await client.post(
        f"{settings.TELEGRAM_API_BASE_URL.rstrip('/')}/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage",
        json={"chat_id": chat_id, "text": text},
    )


async def exchange_vk_code(*, code: str, device_id: str, state: str, code_verifier: str) -> dict:
    settings = get_settings()
    client = await _get_client()
    response = await client.post(
        f"{settings.VK_ID_BASE_URL.rstrip('/')}/oauth2/auth",
        params={
            "grant_type": "authorization_code",
            "redirect_uri": settings.VK_ID_REDIRECT_URI,
            "client_id": settings.VK_ID_CLIENT_ID,
            "code_verifier": code_verifier,
            "state": state,
            "device_id": device_id,
        },
        data={"code": code},
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("error") or not payload.get("access_token"):
        raise ValueError(payload.get("error_description") or payload.get("error") or "VK ID token exchange failed")
    return payload


async def fetch_vk_user(access_token: str) -> dict:
    settings = get_settings()
    client = await _get_client()
    response = await client.post(
        f"{settings.VK_ID_BASE_URL.rstrip('/')}/oauth2/user_info",
        params={"client_id": settings.VK_ID_CLIENT_ID},
        data={"access_token": access_token},
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("error") or not isinstance(payload.get("user"), dict):
        raise ValueError(payload.get("error_description") or payload.get("error") or "VK ID user lookup failed")
    return payload["user"]
