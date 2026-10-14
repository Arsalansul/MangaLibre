import pytest
import pytest_asyncio
from fastapi import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.recommendations import (
    get_personal_recommendations,
    update_recommendation_preferences,
)
from app.models.models import (
    Base,
    Genre,
    Title,
    User,
    UserLibrary,
    UserRecommendationFeedback,
    UserRecommendationPreference,
)
from app.schemas.schemas import RecommendationPreferenceUpdate
from app.services.personal_recommendations import personal_recommendation_service


@pytest_asyncio.fixture
async def database():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        yield db
    await engine.dispose()


@pytest.mark.asyncio
async def test_onboarding_replaces_preferences_and_invalidates_profile(database):
    user = User(
        username="reader",
        email="reader@example.com",
        hashed_password="unused",
        recommendation_onboarding_pending=True,
    )
    genres = [
        Genre(name=f"Genre {index}", slug=f"genre-{index}", kind="genre")
        for index in range(3)
    ]
    database.add_all([user, *genres])
    await database.commit()

    response = await update_recommendation_preferences(
        RecommendationPreferenceUpdate(genre_ids=[genre.id for genre in genres]),
        user,
        database,
    )

    assert response == {
        "genre_ids": [genre.id for genre in genres],
        "onboarding_pending": False,
    }
    assert user.recommendation_profile_version == 2
    rows = list((await database.scalars(
        select(UserRecommendationPreference).order_by(UserRecommendationPreference.genre_id)
    )).all())
    assert [row.genre_id for row in rows] == [genre.id for genre in genres]
    assert {row.weight for row in rows} == {2}


@pytest.mark.asyncio
async def test_personal_row_excludes_known_and_dismissed_titles(database, monkeypatch):
    user = User(
        username="reader", email="reader@example.com", hashed_password="unused"
    )
    fantasy = Genre(name="Fantasy", name_ru="Фэнтези", name_en="Fantasy", slug="fantasy", kind="genre")
    romance = Genre(name="Romance", name_ru="Романтика", name_en="Romance", slug="romance", kind="genre")
    known = Title(
        mangadex_id="known", title="Known", cover_image="/known.jpg",
        available_chapter_languages=["ru"], rating=9, rating_count=100,
    )
    dismissed = Title(
        mangadex_id="dismissed", title="Dismissed", cover_image="/dismissed.jpg",
        available_chapter_languages=["ru"], rating=9, rating_count=100,
    )
    recommended = Title(
        mangadex_id="recommended", title="Recommended", cover_image="/recommended.jpg",
        available_chapter_languages=["ru"], rating=8, rating_count=50,
    )
    known.genres = [fantasy]
    dismissed.genres = [fantasy]
    recommended.genres = [fantasy, romance]
    database.add_all([user, known, dismissed, recommended])
    await database.flush()
    database.add_all([
        UserRecommendationPreference(user_id=user.id, genre_id=fantasy.id, weight=2),
        UserLibrary(user_id=user.id, title_id=known.id, status="completed"),
        UserRecommendationFeedback(user_id=user.id, title_id=dismissed.id),
    ])
    await database.commit()

    async def no_cache(*_args):
        return None

    async def no_store(*_args):
        return None

    monkeypatch.setattr(personal_recommendation_service, "_cached", no_cache)
    monkeypatch.setattr(personal_recommendation_service, "_store", no_store)
    ranked, personalized = await personal_recommendation_service.ranked(
        database, user, language="ru", limit=8
    )

    assert personalized is True
    assert [item.title_id for item in ranked] == [recommended.id]
    assert ranked[0].reasons[0] == "Фэнтези"


@pytest.mark.asyncio
async def test_personal_row_is_empty_without_any_taste(database, monkeypatch):
    user = User(username="reader", email="reader@example.com", hashed_password="unused")
    database.add(user)
    await database.commit()

    async def no_cache(*_args):
        return None

    monkeypatch.setattr(personal_recommendation_service, "_cached", no_cache)
    ranked, personalized = await personal_recommendation_service.ranked(
        database, user, language="ru", limit=8
    )

    assert ranked == []
    assert personalized is False


@pytest.mark.asyncio
async def test_repeated_dismissals_lower_a_similar_cluster_without_erasing_genres(
    database, monkeypatch
):
    user = User(username="reader", email="reader@example.com", hashed_password="unused")
    fantasy = Genre(name="Fantasy", slug="fantasy", kind="genre")
    romance = Genre(name="Romance", slug="romance", kind="genre")
    drama = Genre(name="Drama", slug="drama", kind="genre")
    action = Genre(name="Action", slug="action", kind="genre")
    rejected = [
        Title(
            mangadex_id=f"rejected-{index}", title=f"Rejected {index}",
            cover_image=f"/rejected-{index}.jpg", available_chapter_languages=["ru"],
        )
        for index in range(3)
    ]
    same_cluster = Title(
        mangadex_id="same-cluster", title="Same cluster", cover_image="/same.jpg",
        available_chapter_languages=["ru"], rating=10, rating_count=1000,
    )
    alternative = Title(
        mangadex_id="alternative", title="Alternative", cover_image="/alternative.jpg",
        available_chapter_languages=["ru"], rating=7, rating_count=10,
    )
    for title in rejected:
        title.genres = [fantasy, romance, drama]
    same_cluster.genres = [fantasy, romance, drama, action]
    alternative.genres = [fantasy, action]
    database.add_all([user, *rejected, same_cluster, alternative])
    await database.flush()
    database.add(UserRecommendationPreference(
        user_id=user.id, genre_id=fantasy.id, weight=2
    ))
    database.add_all([
        UserRecommendationFeedback(user_id=user.id, title_id=title.id)
        for title in rejected
    ])
    await database.commit()

    async def no_cache(*_args):
        return None

    async def no_store(*_args):
        return None

    monkeypatch.setattr(personal_recommendation_service, "_cached", no_cache)
    monkeypatch.setattr(personal_recommendation_service, "_store", no_store)
    ranked, _ = await personal_recommendation_service.ranked(
        database, user, language="ru", limit=8
    )

    assert [item.title_id for item in ranked] == [alternative.id]
    assert ranked[0].reasons == ("Fantasy",)


def test_one_similar_dismissal_is_only_a_weak_signal():
    penalty, suppress = personal_recommendation_service._negative_signal(
        {1, 2, 3}, [frozenset({1, 2, 3})]
    )

    assert penalty == pytest.approx(0.04)
    assert suppress is False


@pytest.mark.asyncio
async def test_personal_shelf_is_never_cached_by_the_browser(database, monkeypatch):
    user = User(username="reader", email="reader@example.com", hashed_password="unused")
    response = Response()

    async def empty_ranked(*_args, **_kwargs):
        return [], True

    async def empty_titles(*_args, **_kwargs):
        return []

    monkeypatch.setattr(personal_recommendation_service, "ranked", empty_ranked)
    monkeypatch.setattr(personal_recommendation_service, "titles", empty_titles)

    result = await get_personal_recommendations(
        response=response,
        limit=8,
        language="ru",
        current_user=user,
        db=database,
    )

    assert result["items"] == []
    assert response.headers["Cache-Control"] == "private, no-store"
