from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import profile_stats
from app.models.models import (
    Base,
    Genre,
    LogicalChapter,
    Title,
    TitleGenre,
    User,
    UserLibrary,
    UserRating,
    UserReadProgress,
)
from app.schemas.schemas import PersonalProfileStatsResponse, ProfilePrivacyUpdate, PublicLibraryResponse


async def make_db():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


@pytest.mark.asyncio
async def test_empty_profile_has_complete_zero_filled_shape(monkeypatch):
    engine, db = await make_db()
    try:
        user = User(username="empty", email="empty@example.com", hashed_password="unused")
        db.add(user)
        await db.commit()
        monkeypatch.setattr(profile_stats, "utc_today", lambda: date(2026, 10, 7))

        result = await profile_stats.get_personal_profile_stats(user, db)
        parsed = PersonalProfileStatsResponse.model_validate(result)

        assert parsed.summary.model_dump() == {
            "chapters_read": 0,
            "titles_in_library": 0,
            "rated_titles": 0,
            "average_rating": None,
        }
        assert parsed.library_statuses == {
            "reading": 0, "completed": 0, "on_hold": 0,
            "dropped": 0, "plan_to_read": 0,
        }
        assert len(parsed.activity) == 91
        assert parsed.activity[0].date == "2026-07-09"
        assert parsed.activity[-1].date == "2026-10-07"
        assert not any(day.chapters_read for day in parsed.activity)
        assert parsed.top_genres == []
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_profile_stats_aggregate_library_activity_ratings_and_genres(monkeypatch):
    engine, db = await make_db()
    try:
        user = User(username="reader", email="reader@example.com", hashed_password="unused")
        other = User(username="other", email="other@example.com", hashed_password="unused")
        titles = [Title(mangadex_id=f"m-{index}", title=f"Title {index}") for index in range(3)]
        action = Genre(name="Action", name_ru="Экшен", slug="action", kind="genre")
        drama = Genre(name="Drama", slug="drama", kind="genre")
        theme = Genre(name="School", slug="school", kind="tag")
        db.add_all([user, other, *titles, action, drama, theme])
        await db.flush()
        db.add_all([
            UserLibrary(user_id=user.id, title_id=titles[0].id, status="reading"),
            UserLibrary(user_id=user.id, title_id=titles[1].id, status="completed"),
            UserLibrary(user_id=user.id, title_id=titles[2].id, status="reading"),
            UserLibrary(user_id=other.id, title_id=titles[0].id, status="dropped"),
            TitleGenre(title_id=titles[0].id, genre_id=action.id),
            TitleGenre(title_id=titles[1].id, genre_id=action.id),
            TitleGenre(title_id=titles[1].id, genre_id=drama.id),
            TitleGenre(title_id=titles[2].id, genre_id=theme.id),
            UserRating(user_id=user.id, title_id=titles[0].id, score=7),
            UserRating(user_id=user.id, title_id=titles[1].id, score=10),
            UserRating(user_id=other.id, title_id=titles[2].id, score=1),
        ])
        chapters = [
            LogicalChapter(title_id=titles[0].id, chapter_number=str(index))
            for index in range(1, 5)
        ]
        db.add_all(chapters)
        await db.flush()
        today = date(2026, 10, 7)
        db.add_all([
            UserReadProgress(user_id=user.id, logical_chapter_id=chapters[0].id,
                             read_at=datetime(2026, 10, 7, 12, tzinfo=timezone.utc)),
            UserReadProgress(user_id=user.id, logical_chapter_id=chapters[1].id,
                             read_at=datetime(2026, 10, 6, 23, tzinfo=timezone.utc)),
            UserReadProgress(user_id=user.id, logical_chapter_id=chapters[2].id,
                             read_at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
            UserReadProgress(user_id=other.id, logical_chapter_id=chapters[3].id,
                             read_at=datetime(2026, 10, 7, tzinfo=timezone.utc)),
        ])
        await db.commit()
        monkeypatch.setattr(profile_stats, "utc_today", lambda: today)

        result = PersonalProfileStatsResponse.model_validate(
            await profile_stats.get_personal_profile_stats(user, db)
        )

        assert result.summary.model_dump() == {
            "chapters_read": 3,
            "titles_in_library": 3,
            "rated_titles": 2,
            "average_rating": 8.5,
        }
        assert result.library_statuses["reading"] == 2
        assert result.library_statuses["completed"] == 1
        by_date = {item.date: item.chapters_read for item in result.activity}
        assert by_date["2026-10-07"] == 1
        assert by_date["2026-10-06"] == 1
        assert sum(by_date.values()) == 2
        assert [genre.model_dump() for genre in result.top_genres] == [
            {"id": action.id, "slug": "action", "name": "Экшен",
             "title_count": 2, "percent": 66.7},
            {"id": drama.id, "slug": "drama", "name": "Drama",
             "title_count": 1, "percent": 33.3},
        ]
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_public_profile_is_opt_in_and_filters_individual_sections(monkeypatch):
    engine, db = await make_db()
    try:
        user = User(username="Public.Reader", email="public@example.com", hashed_password="unused")
        db.add(user)
        await db.commit()
        await db.refresh(user)
        monkeypatch.setattr(profile_stats, "utc_today", lambda: date(2026, 10, 7))

        with pytest.raises(Exception) as private_error:
            await profile_stats.get_public_profile("public.reader", db, None)
        assert private_error.value.status_code == 404

        privacy = await profile_stats.update_profile_privacy(
            ProfilePrivacyUpdate(
                is_public=True,
                show_activity=False,
                show_library=True,
                show_ratings=False,
                show_genres=False,
            ),
            user,
            db,
        )
        assert privacy == {
            "is_public": True,
            "show_activity": False,
            "show_library": True,
            "show_ratings": False,
            "show_genres": False,
        }

        public = await profile_stats.get_public_profile("PUBLIC.READER", db, None)
        assert public["username"] == "Public.Reader"
        assert public["stats"]["activity"] == []
        assert public["stats"]["summary"]["chapters_read"] == 0
        assert public["stats"]["summary"]["rated_titles"] == 0
        assert public["stats"]["summary"]["average_rating"] is None
        assert public["stats"]["top_genres"] == []
        assert public["stats"]["library_statuses"]["reading"] == 0
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_public_library_is_safe_filterable_and_paginated():
    engine, db = await make_db()
    try:
        user = User(
            username="Library.Reader",
            email="library@example.com",
            hashed_password="unused",
            profile_is_public=True,
            profile_show_library=True,
        )
        titles = [
            Title(
                mangadex_id=f"library-{index}",
                title=f"Title {index}",
                cover_image=f"/covers/{index}.jpg",
                type="manga",
                year=2020 + index,
            )
            for index in range(4)
        ]
        db.add_all([user, *titles])
        await db.flush()
        entries = [
            UserLibrary(
                user_id=user.id,
                title_id=titles[0].id,
                status="reading",
                notes="must stay private",
                reading_language="ja",
                score=10,
                updated_at=datetime(2026, 1, 4, tzinfo=timezone.utc),
            ),
            UserLibrary(user_id=user.id, title_id=titles[1].id, status="completed",
                        updated_at=datetime(2026, 1, 3, tzinfo=timezone.utc)),
            UserLibrary(user_id=user.id, title_id=titles[2].id, status="reading",
                        updated_at=datetime(2026, 1, 2, tzinfo=timezone.utc)),
            UserLibrary(user_id=user.id, title_id=titles[3].id, status="dropped",
                        updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
        ]
        db.add_all(entries)
        await db.commit()

        first_page = PublicLibraryResponse.model_validate(
            await profile_stats.get_public_library(
                "library.reader", status_filter=None, page=1, page_size=2, db=db
            )
        )
        second_page = PublicLibraryResponse.model_validate(
            await profile_stats.get_public_library(
                "LIBRARY.READER", status_filter=None, page=2, page_size=2, db=db
            )
        )
        reading = PublicLibraryResponse.model_validate(
            await profile_stats.get_public_library(
                "Library.Reader", status_filter="reading", page=1, page_size=24, db=db
            )
        )

        assert first_page.total == 4
        assert first_page.status_counts == {
            "reading": 2,
            "completed": 1,
            "on_hold": 0,
            "dropped": 1,
            "plan_to_read": 0,
        }
        assert [item.title.title for item in first_page.items] == ["Title 0", "Title 1"]
        assert [item.title.title for item in second_page.items] == ["Title 2", "Title 3"]
        assert reading.total == 2
        assert [item.title.title for item in reading.items] == ["Title 0", "Title 2"]

        payload = first_page.model_dump()
        serialized = repr(payload)
        for forbidden in ("notes", "reading_language", "user_id", "progress", "rating", "score"):
            assert forbidden not in serialized
        assert set(payload["items"][0]) == {"title", "status"}
        assert set(payload["items"][0]["title"]) == {"id", "title", "cover_image", "type", "year"}
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("username", "is_active", "is_public", "show_library"),
    [
        ("private", True, False, True),
        ("hidden", True, True, False),
        ("inactive", False, True, True),
    ],
)
async def test_public_library_unavailable_states_share_the_same_404(
    username, is_active, is_public, show_library
):
    engine, db = await make_db()
    try:
        db.add(User(
            username=username,
            email=f"{username}@example.com",
            hashed_password="unused",
            is_active=is_active,
            profile_is_public=is_public,
            profile_show_library=show_library,
        ))
        await db.commit()

        errors = []
        for lookup in (username, "unknown"):
            with pytest.raises(Exception) as exc:
                await profile_stats.get_public_library(
                    lookup, status_filter=None, page=1, page_size=24, db=db
                )
            errors.append((exc.value.status_code, exc.value.detail))
        assert errors == [
            (404, "Публичная библиотека не найдена"),
            (404, "Публичная библиотека не найдена"),
        ]
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_reading_days_survive_reinitialization_and_isolate_users(monkeypatch):
    from app.services.reading_streak import record_completion

    engine, db = await make_db()
    try:
        user = User(username="reader", email="reader@example.com", hashed_password="unused")
        title = Title(mangadex_id="streak", title="Test", content_rating="safe", moderation_status="public")
        db.add_all([user, title])
        await db.flush()
        chapter = LogicalChapter(title_id=title.id, chapter_number="1")
        db.add(chapter)
        await db.flush()
        today = date(2026, 10, 5)
        for offset in (6, 5, 4, 1, 1):
            await record_completion(db, user.id, chapter.id, today - timedelta(days=offset))
        await record_completion(db, user.id, -1, today)
        await db.commit()
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(profile_stats, "utc_today", lambda: today)
        assert await profile_stats.get_reading_streak(user, db) == {
            "current": 1, "best": 3, "today_index": 0, "week": [False] * 7,
        }
        await record_completion(db, user.id, chapter.id, today)
        result = await profile_stats.get_reading_streak(user, db)
        assert result["current"] == 2 and result["week"][0]
        assert (await profile_stats.get_reading_streak(User(id=user.id + 1), db))["best"] == 0
        today += timedelta(days=2)
        assert (await profile_stats.get_reading_streak(user, db))["current"] == 0
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_streak_leaders_privacy_ties_and_own_place(monkeypatch):
    from app.models.models import ReadingDay, ReadingRewardClaim

    engine, db = await make_db()
    try:
        today = date(2026, 1, 2)
        monkeypatch.setattr(profile_stats, "utc_today", lambda: today)
        assert await profile_stats.get_streak_leaders(None, db) == []
        readers = [
            User(username=f"reader{i}", email=f"{i}@example.org", hashed_password="unused",
                 profile_is_public=i != 11, profile_show_activity=i != 12, is_active=i != 13)
            for i in range(15)
        ]
        db.add_all(readers)
        title = Title(title="Test", mangadex_id="test")
        db.add(title)
        await db.flush()
        chapter = LogicalChapter(title_id=title.id, chapter_number="1")
        db.add(chapter)
        await db.flush()
        for i, reader in enumerate(readers):
            offsets = [2, 3, 4] if i == 14 else [1] if i == 10 else [0, 1, 4]
            for offset in offsets:
                db.add(ReadingDay(user_id=reader.id, day=today - timedelta(days=offset)))
        for i, offset in enumerate([2, 0]):
            db.add(ReadingRewardClaim(user_id=readers[i].id, logical_chapter_id=chapter.id,
                                      reward_date=today - timedelta(days=offset), amount=0))
        await db.commit()
        top = await profile_stats.get_streak_leaders(None, db)
        assert len(top) == 10
        assert top[0] == dict(username="reader0", avatar=None, place=1, days=3, is_me=False)
        assert all(row["days"] == 2 and row["place"] == 2 for row in top[1:])
        assert {row["username"] for row in top} == {r.username for r in readers[:10]}
        mine = await profile_stats.get_streak_leaders(readers[10], db)
        assert mine[:10] == top
        assert await profile_stats.get_streak_leaders(readers[10], db, offset=10) == mine[10:]
        assert await profile_stats.get_streak_leaders(None, db, offset=11) == []
        assert mine[10] == dict(username="reader10", avatar=None, place=11, days=1, is_me=True)
        assert await profile_stats.get_streak_leaders(readers[11], db) == top
        assert (await profile_stats.get_streak_leaders(readers[0], db))[0]["is_me"]
    finally:
        await db.close()
        await engine.dispose()
