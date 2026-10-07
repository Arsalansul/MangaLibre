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
from app.schemas.schemas import PersonalProfileStatsResponse, ProfilePrivacyUpdate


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
