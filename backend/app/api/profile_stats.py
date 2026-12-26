from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, get_optional_user
from app.database.session import get_db
from app.models.models import Genre, Title, TitleGenre, User, UserLibrary, UserRating, UserReadProgress
from app.schemas.schemas import (
    PersonalProfileStatsResponse,
    ReadingStreakResponse,
    StreakLeader,
    ProfilePrivacyResponse,
    ProfilePrivacyUpdate,
    PublicLibraryResponse,
    PublicProfileResponse,
)
from app.services.reading_streak import reading_streak, streak_leaders
from app.services.storage import StorageBackend, absolute_media_url, get_storage

router = APIRouter()
LIBRARY_STATUSES = ("reading", "completed", "on_hold", "dropped", "plan_to_read")


def utc_today():
    return datetime.now(timezone.utc).date()


@router.get("/me/reading-streak", response_model=ReadingStreakResponse)
async def get_reading_streak(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await reading_streak(db, current_user.id, utc_today())


@router.get("/me/profile-stats", response_model=PersonalProfileStatsResponse)
async def get_personal_profile_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return private, source-neutral reading statistics for one reader."""
    return await build_profile_stats(current_user.id, db)


async def build_profile_stats(user_id: int, db: AsyncSession):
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


def privacy_for(user: User) -> dict[str, bool]:
    return {
        "is_public": user.profile_is_public,
        "show_activity": user.profile_show_activity,
        "show_library": user.profile_show_library,
        "show_ratings": user.profile_show_ratings,
        "show_genres": user.profile_show_genres,
    }


async def _find_public_library_owner(username: str, db: AsyncSession) -> User:
    user = (await db.execute(select(User).where(
        func.lower(User.username) == username.strip().lower(),
        User.is_active.is_(True),
        User.profile_is_public.is_(True),
        User.profile_show_library.is_(True),
    ))).scalar_one_or_none()
    if user is None:
        # Keep every unavailable state indistinguishable: callers must not be
        # able to enumerate private, inactive, or unknown accounts here.
        raise HTTPException(status_code=404, detail="Публичная библиотека не найдена")
    return user


@router.get("/me/profile-privacy", response_model=ProfilePrivacyResponse)
async def get_profile_privacy(current_user: User = Depends(get_current_user)):
    return privacy_for(current_user)


@router.put("/me/profile-privacy", response_model=ProfilePrivacyResponse)
async def update_profile_privacy(
    payload: ProfilePrivacyUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    for key, value in payload.model_dump().items():
        setattr(current_user, f"profile_{key}", value)
    await db.commit()
    return privacy_for(current_user)


@router.get("/public/{username}", response_model=PublicProfileResponse)
async def get_public_profile(
    username: str,
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    user = (await db.execute(select(User).where(
        func.lower(User.username) == username.strip().lower(),
        User.is_active.is_(True),
        User.profile_is_public.is_(True),
    ))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Публичный профиль не найден")
    stats = await build_profile_stats(user.id, db)
    visibility = privacy_for(user)
    if not visibility["show_activity"]:
        stats["summary"]["chapters_read"] = 0
        stats["activity"] = []
    if not visibility["show_library"]:
        stats["summary"]["titles_in_library"] = 0
        stats["library_statuses"] = {status: 0 for status in LIBRARY_STATUSES}
    if not visibility["show_ratings"]:
        stats["summary"]["rated_titles"] = 0
        stats["summary"]["average_rating"] = None
    if not visibility["show_genres"]:
        stats["top_genres"] = []
    return {
        "username": user.username,
        "avatar": absolute_media_url(user.avatar, storage),
        "avatar_frame": user.active_avatar_frame,
        "created_at": user.created_at,
        "visibility": visibility,
        "stats": stats,
    }


@router.get("/public/{username}/library", response_model=PublicLibraryResponse)
async def get_public_library(
    username: str,
    status_filter: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=48),
    db: AsyncSession = Depends(get_db),
):
    """Return only the catalogue-facing portion of an opted-in library."""
    if status_filter is not None and status_filter not in LIBRARY_STATUSES:
        raise HTTPException(status_code=422, detail="Неизвестный статус библиотеки")

    user = await _find_public_library_owner(username, db)
    count_rows = (await db.execute(
        select(UserLibrary.status, func.count(UserLibrary.id))
        .where(UserLibrary.user_id == user.id)
        .group_by(UserLibrary.status)
    )).all()
    status_counts = {status: 0 for status in LIBRARY_STATUSES}
    for library_status, count in count_rows:
        if library_status in status_counts:
            status_counts[library_status] = int(count)

    total = (
        status_counts[status_filter]
        if status_filter is not None
        else sum(status_counts.values())
    )
    query = (
        select(UserLibrary, Title)
        .join(Title, Title.id == UserLibrary.title_id)
        .where(UserLibrary.user_id == user.id)
    )
    if status_filter is not None:
        query = query.where(UserLibrary.status == status_filter)
    rows = (await db.execute(
        query.order_by(
            UserLibrary.updated_at.desc(),
            UserLibrary.id.desc(),
            Title.id.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )).all()
    return {
        "username": user.username,
        "total": total,
        "page": page,
        "page_size": page_size,
        "status_counts": status_counts,
        "items": [
            {
                "title": title,
                "status": entry.status,
            }
            for entry, title in rows
        ],
    }


@router.get("/streak-leaders", response_model=list[StreakLeader])
async def get_streak_leaders(
    current_user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
    offset: Annotated[int | None, Query(ge=0, le=2147483600)] = None,
):
    rows = await streak_leaders(db, utc_today(), current_user.id if current_user else None, offset)
    for row in rows:
        row["avatar"] = absolute_media_url(row["avatar"])
    return rows
