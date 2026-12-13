"""Persist one GitHub report per source and pair of redirect hostnames."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.core.config import get_settings
from app.database.session import background_session
from app.models.models import SourceRedirectReport as Report
from app.services.github_issues import deliver_source_redirect
from app.services.source_failures import blocked_source_redirect

logger = logging.getLogger(__name__)

DELIVERY_INTERVAL_MINUTES = 5
RETRY_DELAY = timedelta(minutes=15)
DELIVERY_TIMEOUT_SECONDS = 45
DELIVERY_BATCH_SIZE = 4
KEY = (Report.source_key, Report.from_host, Report.to_host)
INSERT = {"postgresql": pg_insert, "sqlite": sqlite_insert}


async def record_blocked_redirect(source_key: str, example_path: str, exc: BaseException) -> None:
    redirect = blocked_source_redirect(exc)
    if redirect is None or not get_settings().github_issues_enabled:
        return
    try:
        async with asyncio.timeout(1), background_session() as db:
            now = datetime.now(timezone.utc)
            insert = INSERT[db.get_bind().dialect.name](Report).values(
                source_key=source_key, from_host=redirect.from_host, to_host=redirect.to_host,
                status=redirect.status, example_path=example_path, occurrences=1,
                last_seen_at=now, next_attempt_at=now, post_started=False,
            )
            await db.execute(insert.on_conflict_do_update(
                index_elements=KEY,
                set_={"occurrences": Report.occurrences + 1, "last_seen_at": now},
            ))
            await db.commit()
    except Exception:
        logger.exception("Could not record source redirect for %s", source_key)


async def _claim_next(now: datetime) -> Report | None:
    due = (Report.issue_number.is_(None), Report.next_attempt_at <= now)
    next_key = (
        select(*KEY).where(*due)
        .order_by(Report.next_attempt_at, *KEY)
        .limit(1).with_for_update(skip_locked=True)
        .subquery()
    )
    statement = update(Report).where(
        *due, Report.source_key == next_key.c.source_key,
        Report.from_host == next_key.c.from_host, Report.to_host == next_key.c.to_host,
    ).values(next_attempt_at=now + RETRY_DELAY).returning(Report)
    async with background_session() as db:
        report = (await db.execute(statement)).scalar_one_or_none()
        await db.commit()
    return report


async def _update_report(report: Report, **values) -> None:
    async with background_session() as db:
        await db.execute(update(Report).where(
            Report.source_key == report.source_key,
            Report.from_host == report.from_host,
            Report.to_host == report.to_host,
        ).values(**values))
        await db.commit()


async def drain_source_redirect_reports() -> None:
    if not get_settings().github_issues_enabled:
        return
    for _ in range(DELIVERY_BATCH_SIZE):
        report = await _claim_next(datetime.now(timezone.utc))
        if report is None:
            return

        async def mark_post_started(started: bool) -> None:
            await _update_report(report, post_started=started)

        try:
            async with asyncio.timeout(DELIVERY_TIMEOUT_SECONDS):
                number = await deliver_source_redirect(
                    source_key=report.source_key, from_host=report.from_host,
                    to_host=report.to_host, status=report.status,
                    example_path=report.example_path, post_started=report.post_started,
                    mark_post_started=mark_post_started,
                )
                if number is not None:
                    await _update_report(report, issue_number=number)
        except Exception:
            logger.exception(
                "Could not deliver source redirect for %s (%s → %s)",
                report.source_key, report.from_host, report.to_host,
            )
