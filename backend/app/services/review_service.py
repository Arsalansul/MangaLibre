from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Review, ReviewLike, Title, User, UserRating
from app.schemas.schemas import ReviewCreate, ReviewResponse, ReviewUpdate

ANONYMOUS_USERNAME = "Удалённый пользователь"


def review_response(review: Review, username: str | None, liked_by_me: bool = False) -> ReviewResponse:
    return ReviewResponse(
        id=review.id, title_id=review.title_id, user_id=review.user_id,
        username=username or ANONYMOUS_USERNAME, rating=review.rating,
        heading=None if review.is_deleted else review.heading,
        body="" if review.is_deleted else review.body, is_spoiler=review.is_spoiler,
        likes_count=review.likes_count or 0, liked_by_me=liked_by_me,
        is_deleted=review.is_deleted, edited_at=review.edited_at, created_at=review.created_at,
    )


async def list_reviews(db: AsyncSession, title_id: int, user_id: int | None) -> list[ReviewResponse]:
    rows = (await db.execute(
        select(Review, User.username).outerjoin(User, Review.user_id == User.id)
        .where(Review.title_id == title_id, Review.is_deleted.is_(False))
        .order_by(Review.created_at.desc(), Review.id.desc())
    )).all()
    liked_ids: set[int] = set()
    if user_id and rows:
        ids = [review.id for review, _ in rows]
        liked_ids = set((await db.execute(select(ReviewLike.review_id).where(
            ReviewLike.user_id == user_id, ReviewLike.review_id.in_(ids)))).scalars())
    return [review_response(review, username, review.id in liked_ids) for review, username in rows]


async def get_user_review(db: AsyncSession, title_id: int, user: User) -> ReviewResponse:
    row = (await db.execute(
        select(Review, User.username).outerjoin(User, Review.user_id == User.id).where(
            Review.title_id == title_id, Review.user_id == user.id,
            Review.is_deleted.is_(False))
    )).one_or_none()
    if not row:
        raise HTTPException(404, "Отзыв не найден")
    review, username = row
    liked = bool(await db.scalar(select(ReviewLike.id).where(
        ReviewLike.user_id == user.id, ReviewLike.review_id == review.id)))
    return review_response(review, username, liked)


async def _rating(db: AsyncSession, user_id: int, title_id: int) -> int:
    score = await db.scalar(select(UserRating.score).where(
        UserRating.user_id == user_id, UserRating.title_id == title_id))
    if score is None:
        raise HTTPException(409, "Сначала поставьте тайтлу оценку")
    return score


async def create_review(db: AsyncSession, user: User, title_id: int, data: ReviewCreate) -> ReviewResponse:
    if not await db.scalar(select(Title.id).where(Title.id == title_id).with_for_update()):
        raise HTTPException(404, "Тайтл не найден")
    if await db.scalar(select(Review.id).where(Review.user_id == user.id, Review.title_id == title_id)):
        raise HTTPException(409, "Вы уже оставили отзыв на этот тайтл")
    review = Review(user_id=user.id, title_id=title_id, rating=await _rating(db, user.id, title_id),
                    heading=data.heading, body=data.body, is_spoiler=data.is_spoiler)
    db.add(review)
    await db.commit()
    await db.refresh(review)
    return review_response(review, user.username)


async def update_review(db: AsyncSession, user: User, review_id: int, data: ReviewUpdate) -> ReviewResponse:
    review = await db.scalar(select(Review).where(Review.id == review_id).with_for_update())
    if not review:
        raise HTTPException(404, "Отзыв не найден")
    if review.user_id != user.id:
        raise HTTPException(403, "Можно редактировать только свой отзыв")
    if review.is_deleted:
        raise HTTPException(409, "Отзыв удалён")
    review.rating = await _rating(db, user.id, review.title_id)
    review.heading, review.body, review.is_spoiler = data.heading, data.body, data.is_spoiler
    review.edited_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(review)
    return review_response(review, user.username)


async def soft_delete_review(db: AsyncSession, user: User, review_id: int) -> None:
    review = await db.scalar(select(Review).where(Review.id == review_id).with_for_update())
    if not review:
        raise HTTPException(404, "Отзыв не найден")
    if review.user_id != user.id:
        raise HTTPException(403, "Можно удалить только свой отзыв")
    review.is_deleted, review.heading, review.body = True, None, ""
    await db.commit()


async def toggle_review_like(db: AsyncSession, user: User, review_id: int) -> dict:
    review = await db.scalar(select(Review).where(Review.id == review_id).with_for_update())
    if not review or review.is_deleted:
        raise HTTPException(404, "Отзыв не найден")
    if review.user_id == user.id:
        raise HTTPException(400, "Нельзя лайкать собственный отзыв")
    like = await db.scalar(select(ReviewLike).where(
        ReviewLike.user_id == user.id, ReviewLike.review_id == review_id))
    liked = like is None
    if like:
        await db.delete(like)
    else:
        db.add(ReviewLike(user_id=user.id, review_id=review_id))
    await db.flush()
    review.likes_count = await db.scalar(select(func.count(ReviewLike.id)).where(ReviewLike.review_id == review_id)) or 0
    await db.commit()
    return {"review_id": review_id, "liked": liked, "likes_count": review.likes_count}
