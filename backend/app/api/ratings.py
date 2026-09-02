from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from typing import List

from app.database.session import get_db
from app.core.auth import get_current_user
from app.models.models import Review, User, UserRating, Title
from app.schemas.schemas import TitleResponse

router = APIRouter()


@router.post("/{title_id}")
async def rate_title(
    title_id: int,
    score: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if score < 1 or score > 10:
        raise HTTPException(status_code=400, detail="Оценка должна быть от 1 до 10")

    # Check title exists
    # Serialize rating upserts and aggregate recalculation per title. Without
    # this lock concurrent commits can publish stale average/count values.
    title_result = await db.execute(select(Title).where(Title.id == title_id).with_for_update())
    title = title_result.scalar_one_or_none()
    if not title:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    # Check existing rating
    result = await db.execute(
        select(UserRating).where(
            and_(
                UserRating.user_id == current_user.id,
                UserRating.title_id == title_id,
            )
        )
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing.score = score
    else:
        rating = UserRating(
            user_id=current_user.id,
            title_id=title_id,
            score=score,
        )
        db.add(rating)

    # A review and the personal score intentionally share one source of truth.
    # Keep the stored review snapshot in sync so lists do not show a stale score.
    review = await db.scalar(
        select(Review).where(
            Review.user_id == current_user.id,
            Review.title_id == title_id,
            Review.is_deleted.is_(False),
        )
    )
    if review:
        review.rating = score

    await db.commit()

    # Recalculate title rating
    avg_result = await db.execute(
        select(func.avg(UserRating.score), func.count(UserRating.id))
        .where(UserRating.title_id == title_id)
    )
    avg_score, count = avg_result.fetchone()

    title.rating = round(float(avg_score or 0), 1)
    title.rating_count = count or 0
    await db.commit()

    return {"title_id": title_id, "average_score": title.rating, "total_votes": title.rating_count, "user_score": score}


@router.get("/{title_id}")
async def get_ratings(title_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(func.avg(UserRating.score), func.count(UserRating.id))
        .where(UserRating.title_id == title_id)
    )
    avg_score, count = result.fetchone()
    return {
        "title_id": title_id,
        "average_score": round(float(avg_score), 1) if avg_score is not None else None,
        "total_votes": count or 0,
    }


@router.get("/user/{title_id}")
async def get_user_rating(
    title_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(UserRating).where(
            and_(
                UserRating.user_id == current_user.id,
                UserRating.title_id == title_id,
            )
        )
    )
    rating = result.scalar_one_or_none()
    if not rating:
        return {"title_id": title_id, "score": None}
    return {"title_id": title_id, "score": rating.score}
