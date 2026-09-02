from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.library import get_reading_home, mark_chapter_read
from app.models.models import Base, Chapter, Title, User, UserLibrary, UserReadProgress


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
        entry = UserLibrary(user_id=user.id, title_id=title.id, status="reading", reading_language="ru")
        chapters = [
            Chapter(mangadex_id="c1", title_id=title.id, chapter_number="20", language="ru"),
            Chapter(mangadex_id="c2", title_id=title.id, chapter_number="20.5", language="ru"),
        ]
        db.add_all([entry, *chapters])
        await db.commit()

        initial = await get_reading_home(BackgroundTasks(), user, db)
        assert initial[0].new_chapters_count == 0
        assert initial[0].continue_chapter.chapter_number == "20"

        db.add_all([
            Chapter(mangadex_id="c3", title_id=title.id, chapter_number="21", language="ru"),
            Chapter(mangadex_id="c3-alt", title_id=title.id, chapter_number="21.0", language="ru"),
            Chapter(mangadex_id="c4", title_id=title.id, chapter_number="22", language="ru"),
        ])
        await db.commit()
        updated = await get_reading_home(BackgroundTasks(), user, db)
        assert updated[0].new_chapters_count == 2

        await mark_chapter_read(next(ch.id for ch in (await db.execute(select(Chapter))).scalars() if ch.chapter_number == "22"), user, db)
        cleared = await get_reading_home(BackgroundTasks(), user, db)
        assert cleared[0].new_chapters_count == 0
        assert cleared[0].continue_chapter.chapter_number == "22"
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
            chapter = Chapter(mangadex_id=f"c{index}", title_id=title.id, chapter_number="1", language="ru")
            db.add(chapter)
            await db.flush()
            if index in (1, 3):
                db.add(UserReadProgress(user_id=user.id, chapter_id=chapter.id, read_at=now + timedelta(minutes=index)))
        await db.commit()
        result = await get_reading_home(BackgroundTasks(), user, db)
        assert len(result) == 8
        assert [item.title.title for item in result[:2]] == ["M3", "M1"]
        assert result[2].title.title == "M9"
    finally:
        await db.close()
        await engine.dispose()
