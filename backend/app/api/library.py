import logging
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from sqlalchemy.orm import selectinload
from typing import List

from app.database.session import async_session, get_db
from app.core.auth import get_current_user
from app.models.models import User, UserFavorite, UserLibrary, Title, UserReadProgress, Chapter
from app.schemas.schemas import LibraryCreate, LibraryUpdate, LibraryResponse, ReadingHomeItem, TitleResponse
from app.services.redis_lock import redis_lock_manager
from app.services.sync_service import SyncService

router = APIRouter()
logger = logging.getLogger(__name__)

# selectinload для вложенного Title в LibraryResponse
_LIBRARY_LOAD_OPTIONS = (
    selectinload(UserLibrary.title).selectinload(Title.genres),
    selectinload(UserLibrary.title).selectinload(Title.authors),
)


def _chapter_value(number: str | None) -> Decimal | None:
    """Comparable MangaDex chapter number; decimals are first-class chapters."""
    try:
        value = Decimal((number or "").strip())
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _unique_numeric_chapters(chapters):
    by_number = {}
    for chapter in chapters:
        value = _chapter_value(chapter.chapter_number)
        if value is not None:
            by_number.setdefault(value, chapter)
    return sorted(by_number.items(), key=lambda item: item[0])


async def _refresh_reading_titles(title_refs: list[tuple[int, str]]) -> None:
    """Best-effort refresh after the home response, deduplicated per title."""
    for title_id, mangadex_id in title_refs:
        try:
            async with redis_lock_manager.lock(f"reading-title:{title_id}", ttl=300) as acquired:
                if not acquired:
                    continue
                async with async_session() as db:
                    await SyncService(db).sync_chapters(mangadex_id, title_id)
        except Exception:
            logger.warning("Reading shelf refresh failed for title_id=%s", title_id, exc_info=True)


@router.get("/reading-home", response_model=List[ReadingHomeItem])
async def get_reading_home(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    entries = (await db.execute(
        select(UserLibrary)
        .where(UserLibrary.user_id == current_user.id, UserLibrary.status == "reading")
        .options(*_LIBRARY_LOAD_OPTIONS)
    )).scalars().all()

    items = []
    initialized = False
    for entry in entries:
        language = entry.reading_language or "ru"
        chapters = (await db.execute(
            select(Chapter).where(Chapter.title_id == entry.title_id, Chapter.language == language)
        )).scalars().all()
        numbered = _unique_numeric_chapters(chapters)

        progress_rows = (await db.execute(
            select(UserReadProgress, Chapter)
            .join(Chapter, UserReadProgress.chapter_id == Chapter.id)
            .where(
                UserReadProgress.user_id == current_user.id,
                Chapter.title_id == entry.title_id,
                Chapter.language == language,
            )
            .order_by(UserReadProgress.read_at.desc(), UserReadProgress.id.desc())
        )).all()
        last_progress, last_read = progress_rows[0] if progress_rows else (None, None)
        last_value = _chapter_value(last_read.chapter_number) if last_read else None

        # Lazy baseline protects existing users (and freshly-added entries) from
        # receiving a badge for the entire historical catalogue.
        if not entry.awareness_initialized:
            entry.awareness_frontier = str(numbered[-1][0]) if numbered else None
            entry.awareness_initialized = True
            initialized = True
        frontier = _chapter_value(entry.awareness_frontier)
        new_count = sum(1 for value, _ in numbered if frontier is not None and value > frontier)

        continue_chapter = None
        if last_value is not None:
            continue_chapter = next((chapter for value, chapter in numbered if value > last_value), None)
            if continue_chapter is None:
                continue_chapter = last_read
        elif numbered:
            continue_chapter = numbered[0][1]

        items.append(ReadingHomeItem(
            library_id=entry.id,
            title=entry.title,
            reading_language=language,
            last_read_chapter=last_read,
            continue_chapter=continue_chapter,
            last_read_at=last_progress.read_at if last_progress else None,
            new_chapters_count=new_count,
        ))

    if initialized:
        await db.commit()
    items.sort(key=lambda item: (
        item.last_read_at is not None,
        item.last_read_at or next(e.created_at for e in entries if e.id == item.library_id),
    ), reverse=True)
    selected = items[:8]
    selected_ids = {item.title.id for item in selected}
    background_tasks.add_task(
        _refresh_reading_titles,
        [(entry.title_id, entry.title.mangadex_id) for entry in entries if entry.title_id in selected_ids],
    )
    return selected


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

    old_status = entry.status
    if data.status:
        entry.status = data.status
    if data.score is not None:
        entry.score = data.score
    if data.notes is not None:
        entry.notes = data.notes
    if data.reading_language is not None and data.reading_language != entry.reading_language:
        entry.reading_language = data.reading_language.lower().replace("_", "-")
        entry.awareness_frontier = None
        entry.awareness_initialized = False
    if data.status == "reading" and old_status != "reading":
        entry.awareness_frontier = None
        entry.awareness_initialized = False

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
    chapter = await db.scalar(select(Chapter).where(Chapter.id == chapter_id))
    if chapter is None:
        raise HTTPException(status_code=404, detail="Глава не найдена")

    entry = await db.scalar(select(UserLibrary).where(
        UserLibrary.user_id == current_user.id,
        UserLibrary.title_id == chapter.title_id,
        UserLibrary.status == "reading",
    ))

    # Check if already marked
    result = await db.execute(
        select(UserReadProgress).where(
            and_(
                UserReadProgress.user_id == current_user.id,
                UserReadProgress.chapter_id == chapter_id,
            )
        )
    )
    existing_progress = result.scalar_one_or_none()
    if not existing_progress:
        progress = UserReadProgress(user_id=current_user.id, chapter_id=chapter_id)
        db.add(progress)

    if entry is not None:
        # Opening a translation also records the per-title reading language.
        # A language switch starts from the current catalogue baseline.
        if entry.reading_language != chapter.language:
            entry.reading_language = chapter.language
            language_chapters = (await db.execute(select(Chapter).where(
                Chapter.title_id == chapter.title_id,
                Chapter.language == chapter.language,
            ))).scalars().all()
            numbered = _unique_numeric_chapters(language_chapters)
            entry.awareness_frontier = str(numbered[-1][0]) if numbered else chapter.chapter_number
            entry.awareness_initialized = True
        else:
            chapter_value = _chapter_value(chapter.chapter_number)
            # Entries created before this feature (and titles just moved into
            # "reading") have no notification baseline yet.  Treat the
            # current catalogue as already known before tracking future reads;
            # otherwise opening chapter 1 would turn every historical chapter
            # into a "new" notification.
            if not entry.awareness_initialized:
                language_chapters = (await db.execute(select(Chapter).where(
                    Chapter.title_id == chapter.title_id,
                    Chapter.language == chapter.language,
                ))).scalars().all()
                numbered = _unique_numeric_chapters(language_chapters)
                entry.awareness_frontier = str(numbered[-1][0]) if numbered else chapter.chapter_number
            else:
                frontier = _chapter_value(entry.awareness_frontier)
                if chapter_value is not None and (frontier is None or chapter_value > frontier):
                    entry.awareness_frontier = str(chapter_value)
            entry.awareness_initialized = True
    await db.commit()
    return {"message": "Уже отмечено как прочитанное" if existing_progress else "Отмечено как прочитанное"}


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
