from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.database.session import get_db
from app.models.models import Genre, TitleGenre, User, UserLibrary, UserRating, UserReadProgress
from app.schemas.schemas import PersonalProfileStatsResponse

router = APIRouter()
LIBRARY_STATUSES = ("reading", "completed", "on_hold", "dropped", "plan_to_read")


def utc_today():
    return datetime.now(timezone.utc).date()


@router.get("/me/profile-stats", response_model=PersonalProfileStatsResponse)
async def get_personal_profile_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return private, source-neutral reading statistics for one reader."""
    user_id = current_user.id
    titles_in_library = int(await db.scalar(
        select(func.count(distinct(UserLibrary.title_id))).where(UserLibrary.user_id == user_id)
    ) or 0)
    chapters_read = int(await db.scalar(
        select(func.count(UserReadProgress.id)).where(UserReadProgress.user_id == user_id)
    ) or 0)
    rating_row = (await db.execute(
        select(func.count(distinct(UserRating.title_id)), func.avg(UserRating.score))
        .where(UserRating.user_id == user_id)
    )).one()

    status_rows = (await db.execute(
        select(UserLibrary.status, func.count(distinct(UserLibrary.title_id)))
        .where(UserLibrary.user_id == user_id)
        .group_by(UserLibrary.status)
    )).all()
    library_statuses = {status: 0 for status in LIBRARY_STATUSES}
    for status, count in status_rows:
        if status in library_statuses:
            library_statuses[status] = int(count)

    today = utc_today()
    first_day = today - timedelta(days=90)
    first_instant = datetime.combine(first_day, datetime.min.time(), tzinfo=timezone.utc)
    read_dates = (await db.execute(
        select(UserReadProgress.read_at).where(
            UserReadProgress.user_id == user_id,
            UserReadProgress.read_at >= first_instant,
        )
    )).scalars().all()
    activity_counts = {}
    for read_at in read_dates:
        day = read_at.date()
        if first_day <= day <= today:
            activity_counts[day] = activity_counts.get(day, 0) + 1
    activity = [
        {"date": (first_day + timedelta(days=offset)).isoformat(),
         "chapters_read": activity_counts.get(first_day + timedelta(days=offset), 0)}
        for offset in range(91)
    ]

    genre_rows = (await db.execute(
        select(
            Genre.id,
            Genre.slug,
            func.coalesce(Genre.name_ru, Genre.name),
            func.count(distinct(UserLibrary.title_id)).label("title_count"),
        )
        .join(TitleGenre, TitleGenre.genre_id == Genre.id)
        .join(UserLibrary, UserLibrary.title_id == TitleGenre.title_id)
        .where(UserLibrary.user_id == user_id, Genre.kind == "genre")
        .group_by(Genre.id, Genre.slug, Genre.name_ru, Genre.name)
        .order_by(func.count(distinct(UserLibrary.title_id)).desc(), Genre.name.asc())
        .limit(8)
    )).all()
    top_genres = [
        {
            "id": genre_id,
            "slug": slug,
            "name": name,
            "title_count": int(title_count),
            # One title may contribute to several genres, so the percentages
            # deliberately do not form a partition of 100 percent.
            "percent": round(title_count * 100 / titles_in_library, 1) if titles_in_library else 0.0,
        }
        for genre_id, slug, name, title_count in genre_rows
    ]
    average = round(float(rating_row[1]), 1) if rating_row[1] is not None else None
    return {
        "summary": {
            "chapters_read": chapters_read,
            "titles_in_library": titles_in_library,
            "rated_titles": int(rating_row[0] or 0),
            "average_rating": average,
        },
        "library_statuses": library_statuses,
        "activity": activity,
        "top_genres": top_genres,
    }
