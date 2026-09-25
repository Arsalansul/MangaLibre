"""Delivery of bug reports to a Telegram group.

Chosen over e-mail for one reason: what a reader writes here has to reach a
person. An SMTP setup that is subtly wrong -- no SPF record, a fresh domain, a
provider that greylists -- fails by delivering into a spam folder, and nothing
about that failure is visible from this side. A bot either posts or returns an
error code.

The whole module is one outbound POST. It holds no state worth persisting, so a
failure to send is logged and swallowed: the reader has already been told the
report was accepted, and there is nothing useful to tell them afterwards.
"""
from __future__ import annotations

import asyncio
import html
import logging
from typing import Optional

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Telegram refuses a sendMessage body longer than this outright. The report text
# is already capped well below it (BUG_REPORT_MAX_LENGTH), but the metadata
# lines are not under our control -- a user agent string can run to hundreds of
# characters -- so the assembled message is cut rather than risked.
MESSAGE_LIMIT = 4096
# Enough to identify a browser; the rest is version noise no triage ever reads.
USER_AGENT_LIMIT = 256

_client: Optional[httpx.AsyncClient] = None
_client_lock = asyncio.Lock()


def redact(text: str) -> str:
    """Take the bot token out of anything on its way to the log.

    The token is part of the path of every request this module makes, so any
    string httpx hands back -- an exception message, a response body, a URL an
    intermediary echoed -- is a candidate to carry it out. Stripping it once on
    the way out is cheaper than auditing each producer, and it holds when a
    later httpx starts putting the request line in places it does not today.
    """
    token = get_settings().TELEGRAM_BOT_TOKEN.strip()
    return text.replace(token, "<token>") if token else text


async def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        async with _client_lock:
            if _client is None:
                settings = get_settings()
                _client = httpx.AsyncClient(
                    base_url=settings.TELEGRAM_API_BASE_URL.rstrip("/"),
                    timeout=settings.TELEGRAM_TIMEOUT_SECONDS,
                )
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _field(label: str, value: str) -> str:
    return f"<b>{html.escape(label)}:</b> {html.escape(value)}"


def build_message(
    *,
    category: str,
    description: str,
    context: str = "",
    page_url: str = "",
    contact: str = "",
    username: str = "",
    user_agent: str = "",
) -> str:
    """Assemble the HTML body of one report.

    HTML rather than MarkdownV2: MarkdownV2 requires escaping eighteen separate
    characters, and a single missed underscore in a URL makes Telegram reject
    the whole message. Here one `html.escape` over every interpolated value is
    the entire escaping rule, which is a rule that can be checked by reading it.

    Every value below is written by whoever filled in the form, so none of it is
    trusted: escaping is what keeps a description containing `<b>` from styling
    the message, or worse, breaking the parse and losing the report.
    """
    header = f"\U0001f41e <b>{html.escape(category)}</b>"
    # Where the reader was, on the header line rather than down with the
    # metadata: in a group's chat list a report is two lines of preview, and
    # "Chapter 12, page 5" there is the difference between triaging from the
    # list and opening every message to find out what it is about.
    if context:
        header += f"\n<i>{html.escape(context)}</i>"
    lines = [header, "", html.escape(description), ""]
    if page_url:
        lines.append(_field("Page", page_url))
    lines.append(_field("User", username or "anonymous"))
    if contact:
        lines.append(_field("Contact", contact))
    if user_agent:
        lines.append(_field("Browser", user_agent[:USER_AGENT_LIMIT]))

    message = "\n".join(lines)
    if len(message) > MESSAGE_LIMIT:
        # Cut rather than drop: a truncated report still names the page and the
        # category, and those are what triage starts from.
        message = message[: MESSAGE_LIMIT - 1] + "…"
    return message


async def send_bug_report(message: str) -> bool:
    """Post one assembled report. Returns whether Telegram accepted it.

    Never raises. This runs in a BackgroundTask after the response has gone out,
    where an exception would only reach the server log as an unhandled error
    with no request to attach it to.
    """
    settings = get_settings()
    if not settings.bug_reports_enabled:
        logger.warning("Bug report dropped: Telegram is not configured")
        return False

    try:
        client = await _get_client()
        response = await client.post(
            f"/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": settings.TELEGRAM_BUG_CHAT_ID,
                "text": message,
                "parse_mode": "HTML",
                # A report's page URL is a link into this site, and a preview
                # card of a manga page under every report makes the group
                # unreadable. Reports from a spammer would carry their links.
                "link_preview_options": {"is_disabled": True},
            },
        )
    except httpx.HTTPError as exc:
        # The class is named separately because a mapped transport error often
        # carries no message at all: a bare ReadTimeout stringifies to "" and
        # wrote a log line with an empty space where the cause belongs.
        logger.warning(
            "Bug report could not be delivered to Telegram: %s: %s",
            type(exc).__name__, redact(str(exc)),
        )
        return False

    if response.status_code != 200:
        # The body names the reason -- a bot removed from the group, a wrong
        # chat id, a message Telegram would not parse -- and without it the
        # failure is indistinguishable from an outage.
        logger.warning(
            "Telegram refused a bug report (HTTP %s): %s",
            response.status_code,
            redact(response.text[:500]),
        )
        return False
    return True
