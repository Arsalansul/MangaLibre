from app.services.content_moderation import public_title_clause
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth import get_current_user
from app.core.security import decode_token
from app.database.session import get_db
from app.models.models import (
    Genre,
    Title,
    User,
    UserFavorite,
    UserLibrary,
    UserRecommendationFeedback,
    UserRecommendationPreference,
)
from app.schemas.schemas import (
    PersonalRecommendationResponse,
    RecommendationPreferenceResponse,
    RecommendationPreferenceUpdate,
    TitleListResponse,
)
from app.services.personal_recommendations import personal_recommendation_service
from app.services.similar_titles import similar_titles_service

router = APIRouter()
personal_router = APIRouter()
optional_bearer = HTTPBearer(auto_error=False)


@personal_router.get("/preferences", response_model=RecommendationPreferenceResponse)
async def get_recommendation_preferences(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    genre_ids = list((await db.scalars(
        select(UserRecommendationPreference.genre_id)
        .where(UserRecommendationPreference.user_id == current_user.id)
        .order_by(UserRecommendationPreference.id)
    )).all())
    return {
        "genre_ids": genre_ids,
        "onboarding_pending": current_user.recommendation_onboarding_pending,
    }


@personal_router.put("/preferences", response_model=RecommendationPreferenceResponse)
async def update_recommendation_preferences(
    payload: RecommendationPreferenceUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if payload.completed and payload.genre_ids and len(payload.genre_ids) < 3:
        raise HTTPException(status_code=422, detail="Выберите минимум три жанра или пропустите опрос")

    genres = []
    if payload.genre_ids:
        genres = list((await db.scalars(
            select(Genre).where(Genre.id.in_(payload.genre_ids))
        )).all())
        if len(genres) != len(payload.genre_ids):
            raise HTTPException(status_code=422, detail="Один из жанров больше недоступен")

    existing = list((await db.scalars(
        select(UserRecommendationPreference)
        .where(UserRecommendationPreference.user_id == current_user.id)
    )).all())
    for item in existing:
        await db.delete(item)
    kinds = {genre.id: genre.kind for genre in genres}
    for genre_id in payload.genre_ids:
        db.add(UserRecommendationPreference(
            user_id=current_user.id,
            genre_id=genre_id,
            weight=2 if kinds.get(genre_id) == "genre" else 1,
        ))
    if payload.completed:
        current_user.recommendation_onboarding_pending = False
    current_user.recommendation_profile_version += 1
    await db.commit()
    return {
        "genre_ids": payload.genre_ids,
        "onboarding_pending": current_user.recommendation_onboarding_pending,
    }


@personal_router.get("/for-me", response_model=PersonalRecommendationResponse)
async def get_personal_recommendations(
    response: Response,
    limit: int = Query(8, ge=1, le=20),
    language: str = Query("ru", pattern="^(ru|en)$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Redis owns the disposable server-side cache. A browser cache cannot be
    # invalidated by the feedback PUT (a different URL), so it must never keep
    # a personalized shelf after the reader dismisses an item.
    response.headers["Cache-Control"] = "private, no-store"
    ranked, personalized = await personal_recommendation_service.ranked(
        db, current_user, language=language, limit=limit
    )
    rows = await personal_recommendation_service.titles(db, ranked)
    return {
        "items": [
            {"title": title, "reasons": list(item.reasons)}
            for title, item in rows
        ],
        "personalized": personalized,
        "needs_more_taste": not personalized,
    }


@personal_router.put("/feedback/{title_id}", status_code=204)
async def dismiss_personal_recommendation(
    title_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not await db.scalar(select(Title.id).where(Title.id == title_id, public_title_clause())):
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    existing = await db.scalar(select(UserRecommendationFeedback).where(
        UserRecommendationFeedback.user_id == current_user.id,
        UserRecommendationFeedback.title_id == title_id,
    ))
    if existing is None:
        db.add(UserRecommendationFeedback(user_id=current_user.id, title_id=title_id))
    current_user.recommendation_profile_version += 1
    await db.commit()
    return Response(status_code=204)


async def optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    if credentials is None:
        return None
    payload = decode_token(credentials.credentials)
    if payload is None or payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    try:
        user_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    user = await db.scalar(select(User).where(User.id == user_id, User.is_active.is_(True)))
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    return user


@router.get("/{title_id}/similar", response_model=TitleListResponse)
async def get_similar_titles(
    title_id: int,
    limit: int = Query(6, ge=1, le=6),
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(optional_current_user),
):
    source = await db.scalar(
        select(Title)
        .where(
            Title.id == title_id,
            public_title_clause(),
        )
        .options(selectinload(Title.genres), selectinload(Title.authors))
    )
    if source is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    excluded_ids = {title_id}
    if user is not None:
        library_ids = await db.scalars(
            select(UserLibrary.title_id).where(UserLibrary.user_id == user.id)
        )
        favorite_ids = await db.scalars(
            select(UserFavorite.title_id).where(UserFavorite.user_id == user.id)
        )
        excluded_ids.update(library_ids.all())
        excluded_ids.update(favorite_ids.all())

    ranked_ids = await similar_titles_service.ranked_base_ids(db, source)
    items = await similar_titles_service.titles_by_rank(
        db, ranked_ids, excluded_ids, limit
    )
    return {"total": len(items), "items": items}
