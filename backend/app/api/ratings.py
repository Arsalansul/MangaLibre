from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_

from app.database.session import get_db
from app.core.auth import get_current_user
from app.models.models import Review, User, UserRating, Title
from app.services.rating_aggregate import rebuild_title_rating
from app.services.content_moderation import public_title_clause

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
    title_result = await db.execute(select(Title).where(
        Title.id == title_id, public_title_clause(),
    ).with_for_update())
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

    await db.flush()

    # Rebuild from the imported starting weight plus current local votes. This
    # also handles a reader changing an existing vote without double counting.
    await rebuild_title_rating(db, title)
    current_user.recommendation_profile_version += 1
    await db.commit()

    return {"title_id": title_id, "average_score": title.rating, "total_votes": title.rating_count, "user_score": score}


@router.get("/{title_id}")
async def get_ratings(title_id: int, db: AsyncSession = Depends(get_db)):
    title = await db.scalar(select(Title).where(Title.id == title_id, public_title_clause()))
    if title is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    return {
        "title_id": title_id,
        "average_score": title.rating if title.rating_count else None,
        "total_votes": title.rating_count,
    }


@router.get("/user/{title_id}")
async def get_user_rating(
    title_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not await db.scalar(select(Title.id).where(Title.id == title_id, public_title_clause())):
        raise HTTPException(status_code=404, detail="Тайтл не найден")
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
