from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.models import Title, UserLibrary
from app.services.chapter_listing import stored_title_chapters
from app.services.content_moderation import public_title_clause


# Update copy lives with the release that introduced it. Stable keys make read
# receipts survive wording fixes and locale additions.
SITE_UPDATES = (
    {
        "key": "notifications-launch",
        "published_at": datetime(2026, 11, 27, tzinfo=timezone.utc),
        "title": "Уведомления теперь в шапке",
        "message": "Колокольчик соберёт новые главы из списка «Читаю» и важные обновления MangaLibre.",
        "href": "/notifications",
    },
)


def _chapter_value(number: str | None) -> Decimal | None:
    try:
        value = Decimal((number or "").strip())
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


async def notification_feed(db: AsyncSession, user_id: int) -> dict:
    entries = (await db.execute(
        select(UserLibrary)
        .join(Title, Title.id == UserLibrary.title_id)
        .where(
            UserLibrary.user_id == user_id,
            UserLibrary.status == "reading",
            public_title_clause(),
        )
        .options(
            selectinload(UserLibrary.title).selectinload(Title.genres),
            selectinload(UserLibrary.title).selectinload(Title.authors),
        )
    )).scalars().all()

    items: list[dict] = []
    dirty = False
    for entry in entries:
        chapters = await stored_title_chapters(
            db, entry.title_id, language=entry.reading_language or "ru"
        )
        by_number = {}
        for chapter in chapters:
            value = _chapter_value(chapter.chapter_number)
            if value is not None:
                by_number.setdefault(value, chapter)
        numbered = sorted(by_number.items(), key=lambda item: item[0])

        if not entry.awareness_initialized:
            entry.awareness_frontier = str(numbered[-1][0]) if numbered else None
            entry.awareness_initialized = True
            dirty = True
        frontier = _chapter_value(entry.awareness_frontier)
        unseen = [(value, chapter) for value, chapter in numbered if frontier is not None and value > frontier]
        if not unseen:
            continue
        first = unseen[0][1]
        latest = unseen[-1][1]
        published_at = latest.published_at or entry.updated_at or entry.created_at
        items.append({
            "id": f"chapters:{entry.id}",
            "kind": "new_chapters",
            "title": entry.title.title,
            "message": "",
            "href": first.external_url or f"/read/{entry.title_id}/{first.id}",
            "created_at": published_at,
            "is_read": False,
            "count": len(unseen),
            "library_id": entry.id,
            # TitleResponse applies the shared cover URL policy; the client also
            # receives every localized spelling needed by getLocalizedTitle.
            "title_data": entry.title,
            "first_chapter_number": first.chapter_number,
            "latest_chapter_number": latest.chapter_number,
        })

    for update in SITE_UPDATES:
        items.append({
            "id": f"site:{update['key']}",
            "kind": "site_update",
            "title": update["title"],
            "message": update["message"],
            "href": update["href"],
            "created_at": update["published_at"],
            # Site updates are editorial information, not an inbox task. They
            # stay visible and never contribute to the unread badge.
            "is_read": True,
            "count": 1,
        })

    if dirty:
        await db.commit()
    # PostgreSQL returns aware timestamps while SQLite's test driver drops the
    # timezone. A numeric key keeps ordering deterministic in both without
    # changing the datetime serialized by the API.
    items.sort(
        key=lambda item: (
            item["created_at"].replace(tzinfo=timezone.utc)
            if item["created_at"].tzinfo is None
            else item["created_at"]
        ).timestamp(),
        reverse=True,
    )
    return {"items": items, "unread_count": sum(item["count"] for item in items if not item["is_read"])}


async def mark_notification_read(db: AsyncSession, user_id: int, notification_id: str) -> None:
    kind, separator, key = notification_id.partition(":")
    if not separator:
        raise KeyError(notification_id)
    if kind == "chapters":
        try:
            library_id = int(key)
        except ValueError as exc:
            raise KeyError(notification_id) from exc
        entry = await db.scalar(select(UserLibrary).where(
            UserLibrary.id == library_id,
            UserLibrary.user_id == user_id,
            UserLibrary.status == "reading",
        ))
        if entry is None:
            raise KeyError(notification_id)
        chapters = await stored_title_chapters(
            db, entry.title_id, language=entry.reading_language or "ru"
        )
        values = [value for chapter in chapters if (value := _chapter_value(chapter.chapter_number)) is not None]
        entry.awareness_frontier = str(max(values)) if values else entry.awareness_frontier
        entry.awareness_initialized = True
    else:
        raise KeyError(notification_id)
    await db.commit()


async def mark_all_notifications_read(db: AsyncSession, user_id: int) -> None:
    feed = await notification_feed(db, user_id)
    for item in feed["items"]:
        if not item["is_read"]:
            await mark_notification_read(db, user_id, item["id"])
