from datetime import date, timedelta

from sqlalchemy import literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import LogicalChapter, ReadingDay, ReadingRewardClaim, Title
from app.services.content_moderation import public_title_clause


async def record_completion(db: AsyncSession, user_id: int, chapter_id: int, today: date):
    # Reward payouts can be disabled, in which case the wallet skips validation.
    eligible = (
        select(literal(user_id), literal(today))
        .select_from(LogicalChapter)
        .join(Title, Title.id == LogicalChapter.title_id)
        .where(LogicalChapter.id == chapter_id, public_title_clause())
    )
    await db.execute(
        insert(ReadingDay).from_select(["user_id", "day"], eligible).on_conflict_do_nothing()
    )


async def reading_streak(db: AsyncSession, user_id: int, today: date):
    # Include historical completions without rewriting the wallet ledger.
    days = select(ReadingDay.day).where(ReadingDay.user_id == user_id).union(
        select(ReadingRewardClaim.reward_date).where(ReadingRewardClaim.user_id == user_id)
    )
    return summarize_days(set((await db.scalars(days)).all()), today)


def summarize_days(days: set[date], today: date):
    step = timedelta(days=1)
    previous = None
    run = best = 0
    for day in sorted(days):
        if day > today:
            break
        run = run + 1 if previous == day - step else 1
        best = max(best, run)
        previous = day
    monday = today - timedelta(days=today.weekday())
    return {
        "current": run if previous in (today, today - step) else 0,
        "best": best,
        "today_index": today.weekday(),
        "week": [i <= today.weekday() and monday + i * step in days for i in range(7)],
    }
