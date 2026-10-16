from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.social import optional_user_id
from app.core.auth import get_current_user
from app.database.session import get_db
from app.models.models import Title, User
from app.schemas.schemas import ReviewCreate, ReviewResponse, ReviewUpdate
from app.services.review_service import create_review, get_user_review, list_reviews, soft_delete_review, toggle_review_like, update_review
from app.services.content_moderation import public_title_clause

router = APIRouter()


async def _require_public_title(db: AsyncSession, title_id: int) -> None:
    if not await db.scalar(select(Title.id).where(Title.id == title_id, public_title_clause())):
        raise HTTPException(404, "Тайтл не найден")


@router.get("/titles/{title_id}/reviews", response_model=list[ReviewResponse])
async def get_reviews(title_id: int, user_id: Optional[int] = Depends(optional_user_id), db: AsyncSession = Depends(get_db)):
    await _require_public_title(db, title_id)
    return await list_reviews(db, title_id, user_id)


@router.get("/titles/{title_id}/reviews/me", response_model=ReviewResponse)
async def get_my_review(title_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await _require_public_title(db, title_id)
    return await get_user_review(db, title_id, user)


@router.post("/titles/{title_id}/reviews", response_model=ReviewResponse, status_code=status.HTTP_201_CREATED)
async def add_review(title_id: int, data: ReviewCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await _require_public_title(db, title_id)
    return await create_review(db, user, title_id, data)


@router.patch("/reviews/{review_id}", response_model=ReviewResponse)
async def edit_review(review_id: int, data: ReviewUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await update_review(db, user, review_id, data)


@router.delete("/reviews/{review_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_review(review_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    await soft_delete_review(db, user, review_id)


@router.put("/reviews/{review_id}/like")
async def toggle_like(review_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await toggle_review_like(db, user, review_id)
