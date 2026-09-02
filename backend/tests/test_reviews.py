import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.main import app
from app.models.models import Base, Review, Title, User, UserRating
from app.schemas.schemas import ReviewCreate, ReviewUpdate
from app.services.review_service import (
    ANONYMOUS_USERNAME,
    create_review,
    list_reviews,
    review_response,
    soft_delete_review,
    toggle_review_like,
    update_review,
)

BODY = "Очень подробный отзыв без сюжетных подробностей. " * 3


async def _session():
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    owner = User(username="owner-review", email="review-owner@example.com", hashed_password="unused")
    reader = User(username="review-reader", email="review-reader@example.com", hashed_password="unused")
    title = Title(mangadex_id="review-title", title="Review title")
    db.add_all([owner, reader, title])
    await db.flush()
    await db.commit()
    return engine, db, owner, reader, title


def test_review_body_and_inline_spoiler_validation() -> None:
    with pytest.raises(ValidationError):
        ReviewCreate(body="too short")
    with pytest.raises(ValidationError):
        ReviewCreate(body=("x" * 100) + " ||unclosed")
    with pytest.raises(ValidationError):
        ReviewCreate(body=("x" * 100) + " ||   ||")
    assert ReviewCreate(body=("x" * 100) + " ||секрет||").body.endswith("||секрет||")


@pytest.mark.asyncio
async def test_review_mutations_require_authentication() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for method, path, body in (
            ("POST", "/api/social/titles/1/reviews", {"body": BODY}),
            ("PATCH", "/api/social/reviews/1", {"body": BODY}),
            ("DELETE", "/api/social/reviews/1", None),
            ("PUT", "/api/social/reviews/1/like", None),
        ):
            response = await client.request(method, path, json=body)
            assert response.status_code == 401, (method, path, response.text)


@pytest.mark.asyncio
async def test_review_requires_rating_and_is_unique_per_user_title() -> None:
    engine, db, owner, _, title = await _session()
    try:
        with pytest.raises(HTTPException) as unrated:
            await create_review(db, owner, title.id, ReviewCreate(body=BODY))
        assert unrated.value.status_code == 409

        db.add(UserRating(user_id=owner.id, title_id=title.id, score=8))
        await db.commit()
        created = await create_review(db, owner, title.id, ReviewCreate(
            heading=" Хорошо ", body=BODY, is_spoiler=True))
        assert created.rating == 8
        assert created.heading == "Хорошо"
        with pytest.raises(HTTPException) as duplicate:
            await create_review(db, owner, title.id, ReviewCreate(body=BODY))
        assert duplicate.value.status_code == 409
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_review_owner_edit_soft_delete_and_anonymous_response() -> None:
    engine, db, owner, reader, title = await _session()
    try:
        rating = UserRating(user_id=owner.id, title_id=title.id, score=7)
        db.add(rating)
        await db.commit()
        created = await create_review(db, owner, title.id, ReviewCreate(body=BODY))
        with pytest.raises(HTTPException) as forbidden:
            await update_review(db, reader, created.id, ReviewUpdate(body=BODY + " edit"))
        assert forbidden.value.status_code == 403

        rating.score = 9
        await db.commit()
        edited = await update_review(db, owner, created.id, ReviewUpdate(body=BODY + " edit"))
        assert edited.rating == 9
        assert edited.edited_at is not None

        await soft_delete_review(db, owner, created.id)
        review = await db.get(Review, created.id)
        assert review.is_deleted and review.body == "" and review.heading is None
        public = review_response(review, None)
        assert public.username == ANONYMOUS_USERNAME
        assert public.user_id == owner.id
        with pytest.raises(HTTPException) as deleted_edit:
            await update_review(db, owner, created.id, ReviewUpdate(body=BODY))
        assert deleted_edit.value.status_code == 409
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_review_like_toggles_and_own_review_is_rejected() -> None:
    engine, db, owner, reader, title = await _session()
    try:
        db.add(UserRating(user_id=owner.id, title_id=title.id, score=10))
        await db.commit()
        created = await create_review(db, owner, title.id, ReviewCreate(body=BODY))
        with pytest.raises(HTTPException) as own_like:
            await toggle_review_like(db, owner, created.id)
        assert own_like.value.status_code == 400
        assert await toggle_review_like(db, reader, created.id) == {
            "review_id": created.id, "liked": True, "likes_count": 1}
        assert (await list_reviews(db, title.id, reader.id))[0].liked_by_me is True
        assert await toggle_review_like(db, reader, created.id) == {
            "review_id": created.id, "liked": False, "likes_count": 0}
    finally:
        await db.close()
        await engine.dispose()
