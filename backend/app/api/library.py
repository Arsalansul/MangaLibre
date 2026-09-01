from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from sqlalchemy.orm import selectinload
from typing import List

from app.database.session import get_db
from app.core.auth import get_current_user
from app.models.models import User, UserFavorite, UserLibrary, Title, UserReadProgress, Chapter
from app.schemas.schemas import LibraryCreate, LibraryUpdate, LibraryResponse, TitleResponse

router = APIRouter()

# selectinload для вложенного Title в LibraryResponse
_LIBRARY_LOAD_OPTIONS = (
    selectinload(UserLibrary.title).selectinload(Title.genres),
    selectinload(UserLibrary.title).selectinload(Title.authors),
)


@router.get("/favorites", response_model=List[TitleResponse])
async def get_favorites(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Title).join(UserFavorite, UserFavorite.title_id == Title.id)
        .where(UserFavorite.user_id == current_user.id)
        .options(selectinload(Title.genres), selectinload(Title.authors))
        .order_by(UserFavorite.created_at.desc())
    )
    return result.scalars().all()


@router.get("/favorites/{title_id}")
async def get_favorite(title_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    favorite = await db.scalar(select(UserFavorite.id).where(
        UserFavorite.user_id == current_user.id, UserFavorite.title_id == title_id))
    return {"title_id": title_id, "is_favorite": favorite is not None}


@router.put("/favorites/{title_id}")
async def add_favorite(title_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    # Locking the title serializes duplicate requests for the same user/title;
    # the database unique constraint remains the final integrity boundary.
    if not await db.scalar(select(Title.id).where(Title.id == title_id).with_for_update()):
        raise HTTPException(404, "Тайтл не найден")
    favorite = await db.scalar(select(UserFavorite).where(
        UserFavorite.user_id == current_user.id, UserFavorite.title_id == title_id))
    if not favorite:
        db.add(UserFavorite(user_id=current_user.id, title_id=title_id))
        await db.commit()
    return {"title_id": title_id, "is_favorite": True}


@router.delete("/favorites/{title_id}", status_code=204)
async def remove_favorite(title_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    favorite = await db.scalar(select(UserFavorite).where(
        UserFavorite.user_id == current_user.id, UserFavorite.title_id == title_id))
    if favorite:
        await db.delete(favorite)
        await db.commit()


@router.get("/", response_model=List[LibraryResponse])
async def get_library(
    status_filter: str = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(UserLibrary)
        .where(UserLibrary.user_id == current_user.id)
        .options(*_LIBRARY_LOAD_OPTIONS)
    )
    if status_filter:
        query = query.where(UserLibrary.status == status_filter)

    query = query.order_by(UserLibrary.updated_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@router.post("/", response_model=LibraryResponse, status_code=status.HTTP_201_CREATED)
async def add_to_library(
    data: LibraryCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Check if already in library
    result = await db.execute(
        select(UserLibrary).where(
            and_(
                UserLibrary.user_id == current_user.id,
                UserLibrary.title_id == data.title_id,
            )
        )
    )
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Тайтл уже в библиотеке")

    # Check title exists
    title_result = await db.execute(select(Title).where(Title.id == data.title_id))
    if not title_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    entry = UserLibrary(
        user_id=current_user.id,
        title_id=data.title_id,
        status=data.status,
        score=data.score,
        notes=data.notes,
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    # Загружаем связи для response_model
    result = await db.execute(
        select(UserLibrary)
        .where(UserLibrary.id == entry.id)
        .options(*_LIBRARY_LOAD_OPTIONS)
    )
    return result.scalar_one()


@router.put("/{library_id}", response_model=LibraryResponse)
async def update_library(
    library_id: int,
    data: LibraryUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(UserLibrary).where(
            and_(
                UserLibrary.id == library_id,
                UserLibrary.user_id == current_user.id,
            )
        )
    )
    entry = result.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Запись не найдена")

    if data.status:
        entry.status = data.status
    if data.score is not None:
        entry.score = data.score
    if data.notes is not None:
        entry.notes = data.notes

    await db.commit()
    await db.refresh(entry)
    result = await db.execute(
        select(UserLibrary)
        .where(UserLibrary.id == entry.id)
        .options(*_LIBRARY_LOAD_OPTIONS)
    )
    return result.scalar_one()


@router.delete("/{library_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_from_library(
    library_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(UserLibrary).where(
            and_(
                UserLibrary.id == library_id,
                UserLibrary.user_id == current_user.id,
            )
        )
    )
    entry = result.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Запись не найдена")

    await db.delete(entry)
    await db.commit()


@router.post("/progress/{chapter_id}")
async def mark_chapter_read(
    chapter_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Check if already marked
    result = await db.execute(
        select(UserReadProgress).where(
            and_(
                UserReadProgress.user_id == current_user.id,
                UserReadProgress.chapter_id == chapter_id,
            )
        )
    )
    if result.scalar_one_or_none():
        return {"message": "Уже отмечено как прочитанное"}

    progress = UserReadProgress(
        user_id=current_user.id,
        chapter_id=chapter_id,
    )
    db.add(progress)
    await db.commit()
    return {"message": "Отмечено как прочитанное"}


@router.get("/progress/{title_id}")
async def get_read_progress(
    title_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(UserReadProgress)
        .join(Chapter)
        .where(
            and_(
                UserReadProgress.user_id == current_user.id,
                Chapter.title_id == title_id,
            )
        )
    )
    progress = result.scalars().all()
    return {
        "title_id": title_id,
        "read_chapters": [p.chapter_id for p in progress],
        "total_read": len(progress),
    }
