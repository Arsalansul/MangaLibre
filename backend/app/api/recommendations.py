from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.security import decode_token
from app.database.session import get_db
from app.models.models import Title, User, UserFavorite, UserLibrary
from app.schemas.schemas import TitleListResponse
from app.services.similar_titles import similar_titles_service

router = APIRouter()
optional_bearer = HTTPBearer(auto_error=False)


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
        .where(Title.id == title_id)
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
