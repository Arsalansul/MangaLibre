from datetime import datetime, timedelta, timezone

import pytest
from fastapi import BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import library
from app.api.library import get_reading_home, mark_chapter_read
from app.models.models import (
    Base,
    LogicalChapter,
    SourceRelease,
    Title,
    User,
    UserLibrary,
    UserReadProgress,
)


async def add_chapter(
    db: AsyncSession,
    title: Title,
    number: str,
    *,
    language: str = "ru",
    source: str = "mangadex",
) -> LogicalChapter:
    """One chapter as the application stores it: a logical row and a release.

    No `chapters` mirror on purpose. That table only ever held MangaDex, so a
    title served from anywhere else has no row in it, and a shelf that reads it
    shows such a title as having no chapters at all.
    """
    logical = LogicalChapter(title_id=title.id, chapter_number=number)
    db.add(logical)
    await db.flush()
    db.add(SourceRelease(
        logical_chapter_id=logical.id,
        source_key=source,
        source_chapter_id=f"{source}-{title.id}-{number}-{language}",
        language=language,
    ))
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


@pytest.mark.asyncio
async def test_reading_shelf_sees_a_title_no_other_source_carries() -> None:
    """A title only one provider carries is still a title being read.

    Nothing mirrors it into `chapters`, which only ever held MangaDex, so a shelf
    built from that table showed the card with no chapter to continue from and no
    badge when the source published more.
    """
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        user = User(username="reader", email="nyora@example.com", hashed_password="unused")
        title = Title(mangadex_id="manga", title="Manga")
        db.add_all([user, title])
        await db.flush()
        db.add(UserLibrary(user_id=user.id, title_id=title.id, status="reading", reading_language="ru"))
        first = await add_chapter(db, title, "1", source="mangapdf")
        await add_chapter(db, title, "2", source="mangapdf")
        await db.commit()

        await mark_chapter_read(first.id, language="ru", current_user=user, db=db)
        shelf = await get_reading_home(BackgroundTasks(), user, db)

        assert shelf[0].last_read_chapter.chapter_number == "1"
        assert shelf[0].continue_chapter.chapter_number == "2"
        assert shelf[0].continue_chapter.source_key == "mangapdf"
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_reading_shelf_falls_back_to_the_language_the_title_has() -> None:
    """A card with nothing to open is worse than a card in another language.

    `reading_language` defaults to Russian on every entry while most of what we
    serve exists only in English, so the preference has to yield to what the
    title actually has.
    """
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        user = User(username="reader", email="fallback@example.com", hashed_password="unused")
        title = Title(mangadex_id="manga", title="Manga")
        db.add_all([user, title])
        await db.flush()
        entry = UserLibrary(
            user_id=user.id, title_id=title.id, status="reading", reading_language="ru"
        )
        db.add(entry)
        await add_chapter(db, title, "1", language="en")
        await add_chapter(db, title, "2", language="en")
        await db.commit()

        shelf = await get_reading_home(BackgroundTasks(), user, db)

        assert shelf[0].reading_language == "en"
        assert shelf[0].continue_chapter.chapter_number == "1"
        # Recorded, so marking a chapter read measures the frontier against the
        # same list the reader was given.
        assert entry.reading_language == "en"
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_shelf_hands_its_own_policy_to_the_refresh(monkeypatch) -> None:
    """The refresh queued here is a background pass, not a reader's request.

    Its volume follows the number of logged-in readers, so an operator who took
    a source out of BACKGROUND_SYNC_EXCLUDED_KEYS' way has to have taken it out
    of this one's too -- otherwise switching a failing source off does nothing
    about the eight requests a second every home page load was making to it.
    """
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    calls = []

    async def record(title_ids, **kwargs):
        calls.append((list(title_ids), kwargs))

    monkeypatch.setattr(library, "refresh_title_sources", record)
    monkeypatch.setattr(
        library.get_settings(), "BACKGROUND_SYNC_EXCLUDED_KEYS", ["mwx-mangabuff"],
        raising=False,
    )
    try:
        user = User(username="reader", email="policy@example.com", hashed_password="x")
        title = Title(mangadex_id="manga", title="Manga")
        db.add_all([user, title])
        await db.flush()
        db.add(UserLibrary(user_id=user.id, title_id=title.id, status="reading"))
        await add_chapter(db, title, "1")
        await db.commit()

        tasks = BackgroundTasks()
        await get_reading_home(tasks, user, db)
        for task in tasks.tasks:
            await task()

        assert calls == [([title.id], {
            "skip_keys": ["mwx-mangabuff"],
            "max_sources": library.SHELF_REFRESH_MAX_SOURCES,
            "budget_seconds": library.SHELF_REFRESH_BUDGET_SECONDS,
        })]
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_shelf_queues_its_refresh_in_shelf_order(monkeypatch) -> None:
    """The budget is spent from the front, so the front has to be the shelf's.

    The list used to be built from the query's own order, which is the order
    rows came back in and has nothing to do with what the reader is looking at.
    """
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    calls = []

    async def record(title_ids, **kwargs):
        calls.append(list(title_ids))

    monkeypatch.setattr(library, "refresh_title_sources", record)
    try:
        user = User(username="reader", email="order@example.com", hashed_password="x")
        first = Title(mangadex_id="a", title="A")
        second = Title(mangadex_id="b", title="B")
        db.add_all([user, first, second])
        await db.flush()
        db.add_all([
            UserLibrary(user_id=user.id, title_id=first.id, status="reading"),
            UserLibrary(user_id=user.id, title_id=second.id, status="reading"),
        ])
        for title in (first, second):
            await add_chapter(db, title, "1")
        await db.commit()

        tasks = BackgroundTasks()
        shelf = await get_reading_home(tasks, user, db)
        for task in tasks.tasks:
            await task()

        assert calls == [[item.title.id for item in shelf]]
    finally:
        await db.close()
        await engine.dispose()
