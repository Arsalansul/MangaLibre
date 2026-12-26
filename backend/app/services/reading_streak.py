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


async def streak_leaders(db: AsyncSession, today: date, viewer_id: int | None, offset: int | None = None):
    from sqlalchemy import Integer, cast, func, or_
    from app.models.models import User

    # UNION deduplicates both multiple rewards and days present in both sources.
    days = select(ReadingDay.user_id, ReadingDay.day).where(ReadingDay.day <= today).union(
        select(ReadingRewardClaim.user_id, ReadingRewardClaim.reward_date)
        .where(ReadingRewardClaim.reward_date <= today)
    ).cte("days")
    # Consecutive dates have the same day number minus their position.
    day_number = (
        func.julianday(days.c.day) if db.get_bind().dialect.name == "sqlite"
        else days.c.day - date(1970, 1, 1)
    )
    position = func.row_number().over(partition_by=days.c.user_id, order_by=days.c.day)
    runs = (
        select(days.c.user_id, days.c.day, (day_number - cast(position, Integer)).label("run"))
        .join(User, User.id == days.c.user_id)
        .where(User.is_active, User.profile_is_public, User.profile_show_activity)
        .cte("runs")
    )
    active = (
        select(runs.c.user_id, func.count().label("length"))
        .group_by(runs.c.user_id, runs.c.run)
        .having(func.max(runs.c.day) >= today - timedelta(days=1))
        .cte("active")
    )
    ranked = select(
        active,
        func.rank().over(order_by=active.c.length.desc()).label("place"),
        func.row_number().over(order_by=(active.c.length.desc(), active.c.user_id)).label("row_num"),
    ).cte("ranked")
    # The home preview includes the viewer. Dialog pages use one lookahead row.
    visible = (
        or_(ranked.c.row_num <= 10, ranked.c.user_id == viewer_id)
        if offset is None else ranked.c.row_num.between(offset + 1, offset + 21)
    )
    rows = await db.execute(
        select(User.username, User.avatar, ranked.c.place, ranked.c.length, ranked.c.user_id)
        .join(User, User.id == ranked.c.user_id)
        .where(visible)
        .order_by(ranked.c.row_num)
    )
    return [
        dict(username=row.username, avatar=row.avatar, place=row.place, days=row.length, is_me=row.user_id == viewer_id)
        for row in rows
    ]
