from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
import pytest

from app.models.models import Base, LogicalChapter, SourceRelease, Title, User, UserLibrary
from app.schemas.schemas import NotificationFeed
from app.services.notifications import mark_all_notifications_read, mark_notification_read, notification_feed


async def add_chapter(db: AsyncSession, title_id: int, number: str) -> None:
    chapter = LogicalChapter(title_id=title_id, chapter_number=number)
    db.add(chapter)
    await db.flush()
    db.add(SourceRelease(
        logical_chapter_id=chapter.id,
        source_key="mangadex",
        source_chapter_id=f"chapter-{number}",
        language="ru",
    ))


@pytest.mark.asyncio
async def test_notification_baseline_new_chapter_and_read_receipts() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        user = User(username="reader", email="bell@example.com", hashed_password="unused")
        title = Title(mangadex_id="bell-title", title="Bell title", cover_image="/api/mwx/covers/1")
        db.add_all([user, title])
        await db.flush()
        entry = UserLibrary(user_id=user.id, title_id=title.id, status="reading", reading_language="ru")
        db.add(entry)
        await add_chapter(db, title.id, "1")
        await db.commit()

        initial = await notification_feed(db, user.id)
        assert [item["kind"] for item in initial["items"]] == ["site_update"]
        assert initial["unread_count"] == 0

        await add_chapter(db, title.id, "2")
        await add_chapter(db, title.id, "3")
        await db.commit()
        updated = await notification_feed(db, user.id)
        chapter_notice = next(item for item in updated["items"] if item["kind"] == "new_chapters")
        assert chapter_notice["count"] == 2
        assert chapter_notice["title_data"].cover_image == "/api/mwx/covers/1"
        assert chapter_notice["first_chapter_number"] == "2"
        assert chapter_notice["latest_chapter_number"] == "3"
        assert chapter_notice["href"].endswith(f"/{chapter_notice['title_data'].id}/-2")
        assert updated["unread_count"] == 2
        response = NotificationFeed.model_validate(updated)
        response_notice = next(item for item in response.items if item.kind == "new_chapters")
        assert response_notice.title_data.cover_image.startswith("http")

        await mark_notification_read(db, user.id, chapter_notice["id"])
        after_one = await notification_feed(db, user.id)
        assert all(item["kind"] != "new_chapters" for item in after_one["items"])
        assert after_one["unread_count"] == 0

        await mark_all_notifications_read(db, user.id)
        cleared = await notification_feed(db, user.id)
        assert cleared["unread_count"] == 0
        assert cleared["items"][0]["is_read"] is True

        with pytest.raises(KeyError):
            await mark_notification_read(db, user.id, "site:notifications-launch")
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_cannot_mark_another_readers_chapter_notice() -> None:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    try:
        owner = User(username="owner", email="owner-bell@example.com", hashed_password="unused")
        stranger = User(username="stranger", email="stranger-bell@example.com", hashed_password="unused")
        title = Title(mangadex_id="private-bell", title="Private bell")
        db.add_all([owner, stranger, title])
        await db.flush()
        entry = UserLibrary(user_id=owner.id, title_id=title.id, status="reading", awareness_initialized=True, awareness_frontier="1")
        db.add(entry)
        await add_chapter(db, title.id, "2")
        await db.commit()

        with pytest.raises(KeyError):
            await mark_notification_read(db, stranger.id, f"chapters:{entry.id}")
    finally:
        await db.close()
        await engine.dispose()
