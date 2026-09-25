"""Outbound Telegram: bug reports from readers, alerts from the server.

Two directions over one bot, into two different chats. A bug report is written
by a visitor and read by whoever triages; an alert is written by a background
pass and read by whoever runs the server. They are kept apart because a channel
mixing the two is a channel where an alert scrolls past unread.

Telegram was chosen over e-mail for one reason: what a reader writes here has to reach a
person. An SMTP setup that is subtly wrong -- no SPF record, a fresh domain, a
provider that greylists -- fails by delivering into a spam folder, and nothing
about that failure is visible from this side. A bot either posts or returns an
error code.

Every path here is one outbound POST, logged and swallowed on failure. For a
report the reader has already been told it was accepted and there is nothing
useful to tell them afterwards; for an alert the caller is a background pass
whose actual work must not fail because the notification did.
"""
from __future__ import annotations

import asyncio
import enum
import hashlib
import html
import logging
from time import monotonic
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

# What has already been said, per alert key: the digest of the text and the
# moment it went out. In memory on purpose -- a restart is itself news, and the
# first pass after one should say where things stand rather than stay silent
# because the process before it had already complained.
_alerts_said: dict[str, tuple[str, float]] = {}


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


async def _post(chat_id: str, payload: dict, *, what: str) -> bool:
    """One outbound sendMessage. Returns whether Telegram accepted it.

    Never raises: both callers run where an exception has no request to attach
    itself to -- a BackgroundTask after the response has gone, or a scheduler
    job whose real work is already done.
    """
    settings = get_settings()
    try:
        client = await _get_client()
        response = await client.post(
            f"/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": chat_id,
                # A report's page URL is a link into this site, and a preview
                # card of a manga page under every message makes the group
                # unreadable. Messages from a spammer would carry their links.
                "link_preview_options": {"is_disabled": True},
                **payload,
            },
        )
    except httpx.HTTPError as exc:
        # The class is named separately because a mapped transport error often
        # carries no message at all: a bare ReadTimeout stringifies to "" and
        # wrote a log line with an empty space where the cause belongs.
        logger.warning(
            "%s could not be delivered to Telegram: %s: %s",
            what, type(exc).__name__, redact(str(exc)),
        )
        return False

    if response.status_code != 200:
        # The body names the reason -- a bot removed from the group, a wrong
        # chat id, a message Telegram would not parse -- and without it the
        # failure is indistinguishable from an outage.
        logger.warning(
            "Telegram refused %s (HTTP %s): %s",
            what.lower(), response.status_code, redact(response.text[:500]),
        )
        return False
    return True


async def send_bug_report(message: str) -> bool:
    """Post one assembled report. Returns whether Telegram accepted it."""
    settings = get_settings()
    if not settings.bug_reports_enabled:
        logger.warning("Bug report dropped: Telegram is not configured")
        return False
    return await _post(
        settings.TELEGRAM_BUG_CHAT_ID,
        {"text": message, "parse_mode": "HTML"},
        what="A bug report",
    )


class Alert(enum.StrEnum):
    """What became of one call to `send_alert`.

    Four outcomes rather than a boolean because the caller that matters --
    the heartbeat, which withholds its ping when the bot cannot reach anyone --
    has to tell a message that was suppressed on purpose from one that was
    swallowed by a network. Only FAILED is a fault.
    """

    SENT = "sent"
    REPEATED = "repeated"
    DISABLED = "disabled"
    FAILED = "failed"


def forget_alerts() -> None:
    """Drop what has already been said, so the next call says it again."""
    _alerts_said.clear()


async def send_alert(key: str, text: str) -> Alert:
    """Report one condition to the alert chat, at most once per cooldown.

    `key` names the condition, not the occurrence: `canary.retired_chapters`,
    not the count it carried. A condition that has gone bad stays bad until
    someone acts on it, and the same sentence every five minutes is how an
    alert channel becomes one nobody reads.

    Two things reopen the mouth. The cooldown expiring, which turns the alert
    into an hourly reminder that nothing has been fixed; and the text changing,
    which is news -- a count that was 12 and is now 400 says something the
    first message did not, so it goes out immediately.

    Plain text, no parse_mode: an alert carries counts, SQL fragments and
    exception messages, and the one thing worse than an ugly alert is one
    Telegram refused to parse.
    """
    settings = get_settings()
    if not settings.alerts_enabled:
        # Deliberately not a warning. A deploy that has not configured alerts
        # has said so, and a log line per canary per five minutes about a
        # decision already taken is noise of exactly the kind alerts avoid.
        logger.debug("Alert %s not sent: no alert chat is configured", key)
        return Alert.DISABLED

    digest = hashlib.sha256(text.encode()).hexdigest()
    now = monotonic()
    said = _alerts_said.get(key)
    if (said is not None and said[0] == digest
            and now - said[1] < settings.TELEGRAM_ALERT_COOLDOWN_SECONDS):
        logger.debug("Alert %s repeats what was sent %.0fs ago", key, now - said[1])
        return Alert.REPEATED

    if not await _post(
        settings.TELEGRAM_ALERT_CHAT_ID,
        {"text": f"⚠️ {text}"},
        what="An alert",
    ):
        # Not recorded, so the next pass tries again rather than falling silent
        # about a condition nobody has actually been told about.
        return Alert.FAILED

    _alerts_said[key] = (digest, now)
    return Alert.SENT
