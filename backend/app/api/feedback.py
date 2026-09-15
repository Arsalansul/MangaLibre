"""The "report a bug" form.

The only endpoint on this site that an anonymous visitor can use to make it
send something outward, which is what shapes everything here: a per-address
limit, a honeypot, a hard cap on every string, and a refusal when the limit
cannot be checked at all.

The report is handed to Telegram after the response has gone out. A reader who
has written down what went wrong should not be made to wait on somebody else's
API, and there is nothing they could do about a delivery failure anyway.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

from app.core.auth import get_optional_user
from app.core.config import get_settings
from app.models.models import User
from app.schemas.schemas import (
    BUG_REPORT_CATEGORIES,
    BUG_REPORT_MAX_LENGTH,
    BugReportRequest,
)
from app.services.rate_limit import RateLimitUnavailable, rate_limiter
from app.services.telegram import build_message, send_bug_report

logger = logging.getLogger(__name__)

router = APIRouter()
settings = get_settings()

# What the group sees as the first line of a report. Deliberately not the raw
# key: whoever reads these should not have to remember what "page" meant.
CATEGORY_LABELS = {
    "page": "Страница не грузится",
    "chapter": "Ошибка в главе",
    "site": "Ошибка сайта",
    "other": "Другое",
}


@router.get("/config")
async def feedback_config():
    """Whether the form is worth showing, and the limit it should enforce.

    The frontend asks before rendering the button: a deploy with no Telegram
    token has a working site, not a button that fails when pressed.
    """
    return {
        "enabled": settings.bug_reports_enabled,
        "max_length": BUG_REPORT_MAX_LENGTH,
        "categories": list(BUG_REPORT_CATEGORIES),
    }


@router.post("/bug", status_code=202)
async def report_bug(
    payload: BugReportRequest,
    request: Request,
    background: BackgroundTasks,
    current_user: Optional[User] = Depends(get_optional_user),
):
    if not settings.bug_reports_enabled:
        raise HTTPException(503, "Форма обратной связи сейчас недоступна")

    if payload.website:
        # A bot filled the hidden field. Answer exactly as for a real report:
        # telling it apart is the one thing the honeypot must not teach.
        logger.info("Dropped a bug report that filled the honeypot field")
        return {"status": "accepted"}

    # uvicorn runs with --proxy-headers behind nginx (docker-compose.prod.yml),
    # so this is the visitor's address rather than the proxy's. Without that
    # flag every report would share one bucket and the limit would lock out the
    # whole site after three reports.
    identity = request.client.host if request.client else "unknown"
    try:
        within_limit = await rate_limiter.hit(
            "bug-report",
            identity,
            limit=settings.BUG_REPORT_RATE_LIMIT,
            window_seconds=settings.BUG_REPORT_RATE_WINDOW_SECONDS,
        )
    except RateLimitUnavailable:
        # See app/services/rate_limit.py: unmetered is worse than unavailable.
        raise HTTPException(503, "Не удалось отправить. Попробуйте позже")
    if not within_limit:
        raise HTTPException(429, "Слишком много сообщений подряд. Попробуйте через час")

    message = build_message(
        category=CATEGORY_LABELS.get(payload.category, CATEGORY_LABELS["other"]),
        description=payload.description,
        context=payload.context or "",
        page_url=payload.page_url or "",
        contact=payload.contact or "",
        username=current_user.username if current_user else "",
        # Read from the header rather than from the body: the browser sends it
        # anyway, and a value the form could set is a value worth nothing.
        user_agent=request.headers.get("User-Agent", ""),
    )
    background.add_task(send_bug_report, message)
    return {"status": "accepted"}
