from app.services.content_moderation import public_title_clause
import logging
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from sqlalchemy.orm import selectinload
from typing import List

from app.database.session import get_db
from app.core.auth import get_current_user
from app.core.config import get_settings
from app.models.models import (
    LogicalChapter,
    Title,
    User,
    UserFavorite,
    UserLibrary,
    UserReadProgress,
)
from app.schemas.schemas import (
    CompactLibraryResponse, LibraryCreate, LibraryUpdate, LibraryResponse,
    LibraryStatusUpdate, ReadingHomeItem, TitleResponse,
)
from app.services.chapter_listing import stored_title_chapters
from app.services.chapter_refresh import (
    SHELF_REFRESH_BUDGET_SECONDS,
    SHELF_REFRESH_MAX_SOURCES,
    refresh_title_sources,
)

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


async def _numbered_chapters_in_language(db: AsyncSession, title_id: int, language: str):
    """The chapters a reader is actually offered in one language, by number.

    The very list the chapter page builds, and deliberately not the `chapters`
    table: that only ever mirrored MangaDex, so a shelf measured against it is
    blind to every title we serve from anywhere else -- its frontier stays empty
    and each later chapter then reads as unseen.
    """
    return _unique_numeric_chapters(
        await stored_title_chapters(db, title_id, language=language)
    )


def _widest_language(chapters):
    """The language with the most chapters, and that language's numbered list."""
    by_language: dict[str, list] = {}
    for chapter in chapters:
        by_language.setdefault(chapter.language, []).append(chapter)
    if not by_language:
        return None
    language = max(by_language, key=lambda key: len(by_language[key]))
    return language, _unique_numeric_chapters(by_language[language])


async def _refresh_reading_titles(title_ids: list[int]) -> None:
    """Best-effort refresh of the shelf's cards, after the home response.

    Every source each title is mapped to, because this used to pass no source at
    all: `sync_title_chapters` then fell through to the default provider, so a
    title carrying five MWX sources had one of them refreshed and a title with
    no MangaDex mapping raised LookupError on every load, forever.

    The exclusion list is honoured here and not on the title page. Nothing this
    fetches reaches the response that triggered it, and its volume follows the
    number of logged-in readers rather than the number of titles anybody opened
    -- so an operator who switches a source off has switched this off too.
    """
    await refresh_title_sources(
        title_ids,
        skip_keys=get_settings().BACKGROUND_SYNC_EXCLUDED_KEYS,
        max_sources=SHELF_REFRESH_MAX_SOURCES,
        budget_seconds=SHELF_REFRESH_BUDGET_SECONDS,
    )


@router.get("/reading-home", response_model=List[ReadingHomeItem])
async def get_reading_home(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    entries = (await db.execute(
        select(UserLibrary)
        .join(Title, Title.id == UserLibrary.title_id)
        .where(
            UserLibrary.user_id == current_user.id,
            UserLibrary.status == "reading",
            public_title_clause(),
        )
        .options(*_LIBRARY_LOAD_OPTIONS)
    )).scalars().all()

    items = []
    dirty = False
    for entry in entries:
        language = entry.reading_language or "ru"
        numbered = await _numbered_chapters_in_language(db, entry.title_id, language)
        if not numbered:
            # The reading language is a preference, not a promise: it defaults to
            # Russian for every entry, and plenty of titles we serve exist only in
            # English. Offering the widest translation we do have beats a card with
            # nothing to open, and recording it keeps the frontier measured against
            # the same list the reader will see.
            widest = _widest_language(await stored_title_chapters(db, entry.title_id))
            if widest is not None:
                language, numbered = widest
                entry.reading_language = language
                dirty = True
        by_logical = {
            chapter.logical_chapter_id: chapter
            for _, chapter in numbered
            if chapter.logical_chapter_id is not None
        }

        # Progress names a logical chapter, so take the most recent one the shelf
        # can still show in this language rather than the most recent overall: a
        # chapter read in another language has no card to put on the shelf.
        progress_rows = (await db.execute(
            select(UserReadProgress)
            .join(LogicalChapter, LogicalChapter.id == UserReadProgress.logical_chapter_id)
            .where(
                UserReadProgress.user_id == current_user.id,
                LogicalChapter.title_id == entry.title_id,
            )
            .order_by(UserReadProgress.read_at.desc(), UserReadProgress.id.desc())
        )).scalars().all()
        last_progress = next(
            (row for row in progress_rows if row.logical_chapter_id in by_logical),
            None,
        )
        last_read = by_logical[last_progress.logical_chapter_id] if last_progress else None
        last_value = _chapter_value(last_read.chapter_number) if last_read else None

        # Lazy baseline protects existing users (and freshly-added entries) from
        # receiving a badge for the entire historical catalogue.
        if not entry.awareness_initialized:
            entry.awareness_frontier = str(numbered[-1][0]) if numbered else None
            entry.awareness_initialized = True
            dirty = True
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

    if dirty:
        await db.commit()
    items.sort(key=lambda item: (
        item.last_read_at is not None,
        item.last_read_at or next(e.created_at for e in entries if e.id == item.library_id),
    ), reverse=True)
    selected = items[:8]
    # Shelf order, not query order: the budget below is spent from the front,
    # so the card the reader is most likely to open has to be at the front.
    background_tasks.add_task(
        _refresh_reading_titles, [item.title.id for item in selected]
    )
    return selected


@router.get("/favorites", response_model=List[TitleResponse])
async def get_favorites(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Title).join(UserFavorite, UserFavorite.title_id == Title.id)
        .where(
            UserFavorite.user_id == current_user.id,
            public_title_clause(),
        )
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
    if not await db.scalar(select(Title.id).where(
        Title.id == title_id,
        public_title_clause(),
    ).with_for_update()):
        raise HTTPException(404, "Тайтл не найден")
    favorite = await db.scalar(select(UserFavorite).where(
        UserFavorite.user_id == current_user.id, UserFavorite.title_id == title_id))
    if not favorite:
        db.add(UserFavorite(user_id=current_user.id, title_id=title_id))
        current_user.recommendation_profile_version += 1
        await db.commit()
    return {"title_id": title_id, "is_favorite": True}


@router.delete("/favorites/{title_id}", status_code=204)
async def remove_favorite(title_id: int, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    favorite = await db.scalar(select(UserFavorite).where(
        UserFavorite.user_id == current_user.id, UserFavorite.title_id == title_id))
    if favorite:
        await db.delete(favorite)
        current_user.recommendation_profile_version += 1
        await db.commit()


@router.get("/", response_model=List[LibraryResponse])
async def get_library(
    status_filter: str = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(UserLibrary)
        .join(Title, Title.id == UserLibrary.title_id)
        .where(
            UserLibrary.user_id == current_user.id,
            public_title_clause(),
        )
        .options(*_LIBRARY_LOAD_OPTIONS)
    )
    if status_filter:
        query = query.where(UserLibrary.status == status_filter)

    query = query.order_by(UserLibrary.updated_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/state", response_model=List[CompactLibraryResponse])
async def get_library_state(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return (await db.execute(
        select(UserLibrary)
        .join(Title, Title.id == UserLibrary.title_id)
        .where(UserLibrary.user_id == current_user.id, public_title_clause())
        .order_by(UserLibrary.id)
    )).scalars().all()


@router.put("/titles/{title_id}", response_model=CompactLibraryResponse)
async def put_library_title(
    title_id: int,
    data: LibraryStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    title_exists = await db.scalar(
        select(Title.id).where(Title.id == title_id, public_title_clause()).with_for_update()
    )
    if title_exists is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    entry = await db.scalar(select(UserLibrary).where(
        UserLibrary.user_id == current_user.id,
        UserLibrary.title_id == title_id,
    ))
    changed = entry is None or entry.status != data.status
    if entry is None:
        entry = UserLibrary(user_id=current_user.id, title_id=title_id, status=data.status)
        db.add(entry)
    elif changed:
        entry.status = data.status
        if data.status == "reading":
            entry.awareness_frontier = None
            entry.awareness_initialized = False

    if changed:
        current_user.recommendation_profile_version += 1
        await db.commit()
        await db.refresh(entry)
    return entry


@router.delete("/titles/{title_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_library_title_route(
    title_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    entry = await db.scalar(select(UserLibrary).where(
        UserLibrary.user_id == current_user.id,
        UserLibrary.title_id == title_id,
    ))
    if entry is not None:
        await db.delete(entry)
        current_user.recommendation_profile_version += 1
        await db.commit()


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
    title_result = await db.execute(select(Title).where(
        Title.id == data.title_id,
        public_title_clause(),
    ))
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
    current_user.recommendation_profile_version += 1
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

    current_user.recommendation_profile_version += 1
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
    current_user.recommendation_profile_version += 1
    await db.commit()


@router.post("/progress/{logical_chapter_id}")
async def mark_chapter_read(
    logical_chapter_id: int,
    language: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Record a chapter as read, whichever source the reader opened it from.

    `language` is the translation that was open. It only steers the library
    entry's reading language and its new-chapter baseline; the chapter itself is
    read once, so the progress row does not carry it.
    """
    chapter = await db.scalar(
        select(LogicalChapter).where(LogicalChapter.id == logical_chapter_id)
    )
    if chapter is None:
        raise HTTPException(status_code=404, detail="Глава не найдена")

    entry = await db.scalar(select(UserLibrary).where(
        UserLibrary.user_id == current_user.id,
        UserLibrary.title_id == chapter.title_id,
        UserLibrary.status == "reading",
    ))

    existing_progress = await db.scalar(
        select(UserReadProgress).where(
            and_(
                UserReadProgress.user_id == current_user.id,
                UserReadProgress.logical_chapter_id == logical_chapter_id,
            )
        )
    )
    if not existing_progress:
        db.add(UserReadProgress(
            user_id=current_user.id,
            logical_chapter_id=logical_chapter_id,
        ))

    if entry is not None and language:
        # Opening a translation also records the per-title reading language.
        # A language switch starts from the current catalogue baseline.
        if entry.reading_language != language:
            entry.reading_language = language
            numbered = await _numbered_chapters_in_language(db, chapter.title_id, language)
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
                numbered = await _numbered_chapters_in_language(db, chapter.title_id, language)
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
    """Which of the title's chapters this reader has read, as logical chapters.

    One id per chapter regardless of how many translations of it exist, which is
    what the chapter list needs: every row there carries its logical chapter, so
    a chapter read in one source shows as read in all of them.
    """
    read_chapters = (await db.execute(
        select(UserReadProgress.logical_chapter_id)
        .join(LogicalChapter, LogicalChapter.id == UserReadProgress.logical_chapter_id)
        .where(
            and_(
                UserReadProgress.user_id == current_user.id,
                LogicalChapter.title_id == title_id,
            )
        )
    )).scalars().all()
    return {
        "title_id": title_id,
        "read_logical_chapters": list(read_chapters),
        "total_read": len(read_chapters),
    }
