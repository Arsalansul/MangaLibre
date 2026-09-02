from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.recommendations import get_similar_titles
from app.models.models import (
    Author,
    Base,
    Genre,
    Title,
    User,
    UserFavorite,
    UserLibrary,
)
from app.services.similar_titles import MIN_RELEVANCE, similarity_score, similar_titles_service


def _title(
    title_id: int,
    *,
    genre_slugs=(),
    title_type="manga",
    year=2020,
    adult=False,
    author_id=None,
):
    title = Title(
        id=title_id,
        mangadex_id=f"md-{title_id}",
        title=f"Title {title_id}",
        type=title_type,
        year=year,
        is_adult=adult,
    )
    title.genres = [Genre(id=index + 1, name=slug, slug=slug) for index, slug in enumerate(genre_slugs)]
    title.authors = [] if author_id is None else [Author(id=author_id, name=f"Author {author_id}")]
    return title


def test_similarity_uses_weighted_content_components():
    source = _title(1, genre_slugs=("action", "full-color", "aliens"), author_id=7)
    identical = _title(2, genre_slugs=("action", "full-color", "aliens"), author_id=7)
    type_only = _title(3, genre_slugs=("romance",), year=1990)

    assert similarity_score(source, identical) == pytest.approx(1.0)
    assert similarity_score(source, type_only) == pytest.approx(0.12)
    assert similarity_score(source, type_only) < MIN_RELEVANCE


def test_similarity_year_proximity_decays_and_rating_is_not_part_of_score():
    source = _title(1, genre_slugs=("action",), year=2020)
    near = _title(2, genre_slugs=("action",), year=2021)
    far = _title(3, genre_slugs=("action",), year=2030)
    near.rating = 1
    score = similarity_score(source, near)
    near.rating = 10

    assert similarity_score(source, near) == score
    assert score > similarity_score(source, far)


@pytest.mark.asyncio
async def test_authenticated_result_excludes_library_and_favorites(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        user = User(username="reader", email="reader@example.com", hashed_password="unused")
        titles = [Title(mangadex_id=f"md-{i}", title=f"Title {i}") for i in range(1, 5)]
        db.add_all([user, *titles])
        await db.flush()
        db.add_all([
            UserLibrary(user_id=user.id, title_id=titles[1].id, status="completed"),
            UserFavorite(user_id=user.id, title_id=titles[2].id),
        ])
        await db.commit()

        async def ranked(*_args):
            return [title.id for title in titles[1:]]

        monkeypatch.setattr(similar_titles_service, "ranked_base_ids", ranked)
        response = await get_similar_titles(titles[0].id, 6, db, user)

        assert response["total"] == 1
        assert [item.id for item in response["items"]] == [titles[3].id]
    await engine.dispose()


@pytest.mark.asyncio
async def test_guest_result_does_not_apply_personal_exclusions(monkeypatch):
    captured = {}

    async def ranked(*_args):
        return [2, 3]

    async def select_titles(_db, ids, excluded, limit):
        captured.update(ids=list(ids), excluded=excluded, limit=limit)
        return []

    source = _title(1)
    db = SimpleNamespace(scalar=lambda *_args, **_kwargs: None)

    async def scalar(*_args, **_kwargs):
        return source

    db.scalar = scalar
    monkeypatch.setattr(similar_titles_service, "ranked_base_ids", ranked)
    monkeypatch.setattr(similar_titles_service, "titles_by_rank", select_titles)
    response = await get_similar_titles(1, 6, db, None)

    assert response == {"total": 0, "items": []}
    assert captured == {"ids": [2, 3], "excluded": {1}, "limit": 6}
