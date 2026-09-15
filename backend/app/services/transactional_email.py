"""Provider-neutral delivery of transactional e-mail."""
from __future__ import annotations

import asyncio
import html
import logging
from abc import ABC, abstractmethod
from typing import Optional

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class TransactionalEmailSender(ABC):
    @abstractmethod
    async def send_password_reset(self, recipient: str, reset_url: str) -> bool:
        """Deliver one password-reset message."""

    async def close(self) -> None:
        return None


class ResendEmailSender(TransactionalEmailSender):
    def __init__(self, api_key: str, from_address: str, timeout: float = 10.0) -> None:
        self._api_key = api_key
        self._from_address = from_address
        self._client = httpx.AsyncClient(
            base_url="https://api.resend.com",
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}"},
        )

    async def send_password_reset(self, recipient: str, reset_url: str) -> bool:
        safe_url = html.escape(reset_url, quote=True)
        try:
            response = await self._client.post(
                "/emails",
                json={
                    "from": self._from_address,
                    "to": [recipient],
                    "subject": "Восстановление пароля MangaLibre",
                    "text": (
                        "Вы запросили новый пароль для MangaLibre.\n\n"
                        f"Откройте ссылку: {reset_url}\n\n"
                        "Ссылка действует ограниченное время. Если это были не вы, проигнорируйте письмо."
                    ),
                    "html": (
                        '<div style="font-family:Arial,sans-serif;line-height:1.6;color:#171713">'
                        "<h1>Восстановление пароля</h1>"
                        "<p>Вы запросили новый пароль для MangaLibre.</p>"
                        f'<p><a href="{safe_url}">Установить новый пароль</a></p>'
                        "<p>Ссылка действует ограниченное время. Если это были не вы, проигнорируйте письмо.</p>"
                        "</div>"
                    ),
                },
            )
        except httpx.HTTPError:
            logger.warning("Password reset e-mail could not reach Resend", exc_info=True)
            return False
        if response.status_code not in (200, 201):
            logger.warning("Resend refused password reset e-mail (HTTP %s): %s", response.status_code, response.text[:500])
            return False
        return True

    async def close(self) -> None:
        await self._client.aclose()


_sender: Optional[TransactionalEmailSender] = None
_sender_lock = asyncio.Lock()


async def get_email_sender() -> Optional[TransactionalEmailSender]:
    global _sender
    settings = get_settings()
    if not settings.mail_enabled:
        return None
    if _sender is None:
        async with _sender_lock:
            if _sender is None:
                if settings.MAIL_PROVIDER.strip().lower() == "resend":
                    _sender = ResendEmailSender(
                        settings.RESEND_API_KEY,
                        settings.MAIL_FROM,
                        settings.MAIL_API_TIMEOUT_SECONDS,
                    )
    return _sender


async def close_email_sender() -> None:
    global _sender
    if _sender is not None:
        await _sender.close()
        _sender = None


async def deliver_password_reset(recipient: str, reset_url: str) -> bool:
    sender = await get_email_sender()
    if sender is None:
        logger.warning("Password reset e-mail dropped: mail is not configured")
        return False
    return await sender.send_password_reset(recipient, reset_url)
