from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select, or_, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database.session import get_db
from app.models.models import Title, Genre
from app.schemas.schemas import TitleListResponse
from app.services.mangadex_service import mangadex_service

router = APIRouter()


@router.get("/", response_model=TitleListResponse)
async def search(
    q: str = Query("", min_length=1),
    type: Optional[str] = None,
    year: Optional[int] = None,
    genre: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """Поиск по локальной БД (по названию и альт. названиям)"""
    query = select(Title)

    if q:
        # Поиск по title и alt_titles (JSON-массив строк)
        like = f"%{q.lower()}%"
        query = query.where(
            or_(
                func.lower(Title.title).like(like),
                func.lower(text("CAST(alt_titles AS TEXT)")).like(like),
            )
        )
    if type:
        query = query.where(Title.type == type)
    if year:
        query = query.where(Title.year == year)
    if genre:
        query = query.where(Title.genres.any(Genre.name == genre))

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()

    query = (
        query
        .options(selectinload(Title.genres), selectinload(Title.authors))
        .order_by(Title.rating.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    titles = result.scalars().all()

    return TitleListResponse(total=total, items=titles)


@router.get("/mangadex")
async def search_mangadex(
    q: str = Query("", min_length=1),
    limit: int = Query(25, ge=1, le=100),
):
    """Поиск в MangaDex (внешний источник)"""
    try:
        data = await mangadex_service.search_manga(q)
        return data
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ошибка MangaDex: {str(e)}")