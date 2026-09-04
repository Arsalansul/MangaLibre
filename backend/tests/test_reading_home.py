from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.library import get_reading_home, mark_chapter_read
from app.models.models import (
    Base,
    Chapter,
    LogicalChapter,
    SourceRelease,
    Title,
    User,
    UserLibrary,
    UserReadProgress,
)


async def add_chapter(
    db: AsyncSession, title: Title, number: str, *, language: str = "ru"
) -> LogicalChapter:
    """One chapter as the application stores it: logical row, release, mirror.

    The reading shelf reads the legacy `Chapter` mirror while progress and the
    new-chapter baseline read the release, so a fixture that creates only one of
    them tests a state the sync service never produces.
    """
    logical = LogicalChapter(title_id=title.id, chapter_number=number)
    db.add(logical)
    await db.flush()
    identifier = f"{title.id}-{number}-{language}"
    db.add_all([
        SourceRelease(
            logical_chapter_id=logical.id,
            source_key="mangadex",
            source_chapter_id=identifier,
            language=language,
        ),
        Chapter(
            mangadex_id=identifier,
            title_id=title.id,
            chapter_number=number,
            language=language,
            logical_chapter_id=logical.id,
        ),
    ])
    await db.flush()
    return logical


@pytest.mark.asyncio
async def test_reading_home_baseline_unique_badges_and_frontier() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        user = User(username="reader", email="reader@example.com", hashed_password="unused")
        title = Title(mangadex_id="manga", title="Manga")
        db.add_all([user, title])
        await db.flush()
        db.add(UserLibrary(user_id=user.id, title_id=title.id, status="reading", reading_language="ru"))
        await add_chapter(db, title, "20")
        await add_chapter(db, title, "20.5")
        await db.commit()

        initial = await get_reading_home(BackgroundTasks(), user, db)
        assert initial[0].new_chapters_count == 0
        assert initial[0].continue_chapter.chapter_number == "20"

        await add_chapter(db, title, "21")
        await add_chapter(db, title, "21.0")
        latest = await add_chapter(db, title, "22")
        await db.commit()
        updated = await get_reading_home(BackgroundTasks(), user, db)
        assert updated[0].new_chapters_count == 2

        await mark_chapter_read(latest.id, language="ru", current_user=user, db=db)
        cleared = await get_reading_home(BackgroundTasks(), user, db)
        assert cleared[0].new_chapters_count == 0
        assert cleared[0].continue_chapter.chapter_number == "22"
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_marking_one_translation_read_covers_the_chapter() -> None:
    """Progress is per chapter, not per translation of it."""
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        user = User(username="reader", email="both@example.com", hashed_password="unused")
        title = Title(mangadex_id="manga", title="Manga")
        db.add_all([user, title])
        await db.flush()
        logical = await add_chapter(db, title, "1", language="ru")
        db.add(SourceRelease(
            logical_chapter_id=logical.id,
            source_key="nyora-weebcentral",
            source_chapter_id="en-1",
            language="en",
        ))
        await db.commit()

        first = await mark_chapter_read(logical.id, language="ru", current_user=user, db=db)
        second = await mark_chapter_read(logical.id, language="en", current_user=user, db=db)

        assert first["message"] != second["message"]
        rows = (await db.execute(
            UserReadProgress.__table__.select().where(UserReadProgress.user_id == user.id)
        )).all()
        assert len(rows) == 1
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_reading_home_orders_unread_after_last_read() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        user = User(username="reader", email="r2@example.com", hashed_password="unused")
        db.add(user)
        await db.flush()
        now = datetime.now(timezone.utc)
        for index in range(10):
            title = Title(mangadex_id=f"m{index}", title=f"M{index}")
            db.add(title)
            await db.flush()
            db.add(UserLibrary(user_id=user.id, title_id=title.id, status="reading", created_at=now + timedelta(seconds=index)))
            logical = await add_chapter(db, title, "1")
            if index in (1, 3):
                db.add(UserReadProgress(
                    user_id=user.id,
                    logical_chapter_id=logical.id,
                    read_at=now + timedelta(minutes=index),
                ))
        await db.commit()
        result = await get_reading_home(BackgroundTasks(), user, db)
        assert len(result) == 8
        assert [item.title.title for item in result[:2]] == ["M3", "M1"]
        assert result[2].title.title == "M9"
    finally:
        await db.close()
        await engine.dispose()
