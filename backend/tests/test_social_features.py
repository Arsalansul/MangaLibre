import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.library import add_favorite, remove_favorite
from app.api.ratings import rate_title
from app.api.social import (
    add_chapter_comment,
    add_title_comment,
    delete_comment,
    edit_comment,
    remove_reaction,
    set_reaction,
)
from app.main import app
from app.models.models import Base, Chapter, Comment, CommentReaction, Title, User, UserFavorite, UserRating
from app.schemas.schemas import CommentCreate, CommentReactionUpdate, CommentUpdate


async def _social_session():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    db = factory()
    owner = User(username="owner", email="owner@example.com", hashed_password="unused")
    other = User(username="other", email="other@example.com", hashed_password="unused")
    title = Title(mangadex_id="title-1", title="Title")
    db.add_all([owner, other, title])
    await db.flush()
    chapter = Chapter(mangadex_id="chapter-1", title_id=title.id, chapter_number="1")
    db.add(chapter)
    await db.commit()
    return engine, db, owner, other, title, chapter


@pytest.mark.asyncio
async def test_social_mutations_require_authentication() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        requests = (
            ("PUT", "/api/library/favorites/1", None),
            ("DELETE", "/api/library/favorites/1", None),
            ("POST", "/api/ratings/1?score=8", None),
            ("POST", "/api/social/titles/1/comments", {"text": "hello"}),
            ("POST", "/api/social/chapters/1/comments", {"text": "hello"}),
            ("PATCH", "/api/social/comments/1", {"text": "edited"}),
            ("DELETE", "/api/social/comments/1", None),
            ("PUT", "/api/social/comments/1/reaction", {"value": 1}),
            ("DELETE", "/api/social/comments/1/reaction", None),
        )
        for method, path, body in requests:
            response = await client.request(method, path, json=body)
            assert response.status_code == 401, (method, path, response.text)


@pytest.mark.asyncio
async def test_favorites_are_scoped_to_user_and_idempotent() -> None:
    engine, db, owner, other, title, _ = await _social_session()
    try:
        assert (await add_favorite(title.id, owner, db))["is_favorite"] is True
        assert (await add_favorite(title.id, owner, db))["is_favorite"] is True
        await add_favorite(title.id, other, db)
        assert await db.scalar(select(func.count(UserFavorite.id))) == 2

        await remove_favorite(title.id, owner, db)
        remaining = (await db.execute(select(UserFavorite))).scalars().all()
        assert [(favorite.user_id, favorite.title_id) for favorite in remaining] == [(other.id, title.id)]

        with pytest.raises(HTTPException) as missing:
            await add_favorite(999_999, owner, db)
        assert missing.value.status_code == 404
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_rating_enforces_range_and_upserts_per_user() -> None:
    engine, db, owner, other, title, _ = await _social_session()
    try:
        for invalid in (0, 11):
            with pytest.raises(HTTPException) as error:
                await rate_title(title.id, invalid, owner, db)
            assert error.value.status_code == 400

        first = await rate_title(title.id, 10, owner, db)
        updated = await rate_title(title.id, 6, owner, db)
        combined = await rate_title(title.id, 8, other, db)
        assert first["total_votes"] == 1
        assert updated == {"title_id": title.id, "average_score": 6.0, "total_votes": 1, "user_score": 6}
        assert combined == {"title_id": title.id, "average_score": 7.0, "total_votes": 2, "user_score": 8}
        assert await db.scalar(select(func.count(UserRating.id))) == 2
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_comment_replies_must_be_one_level_and_match_target() -> None:
    engine, db, owner, _, title, chapter = await _social_session()
    try:
        root = await add_title_comment(title.id, CommentCreate(text=" root "), owner, db)
        reply = await add_title_comment(title.id, CommentCreate(text="reply", parent_id=root.id), owner, db)
        assert root.text == "root"

        with pytest.raises(HTTPException) as nested:
            await add_title_comment(title.id, CommentCreate(text="nested", parent_id=reply.id), owner, db)
        assert nested.value.status_code == 400

        with pytest.raises(HTTPException) as wrong_target:
            await add_chapter_comment(chapter.id, CommentCreate(text="wrong", parent_id=root.id), owner, db)
        assert wrong_target.value.status_code == 400
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_comment_ownership_soft_delete_and_reactions() -> None:
    engine, db, owner, other, title, _ = await _social_session()
    try:
        created = await add_title_comment(title.id, CommentCreate(text="hello"), owner, db)
        with pytest.raises(HTTPException) as forbidden_edit:
            await edit_comment(created.id, CommentUpdate(text="hijacked"), other, db)
        assert forbidden_edit.value.status_code == 403
        with pytest.raises(HTTPException) as forbidden_delete:
            await delete_comment(created.id, other, db)
        assert forbidden_delete.value.status_code == 403

        with pytest.raises(HTTPException) as invalid_reaction:
            await set_reaction(created.id, CommentReactionUpdate(value=0), other, db)
        assert invalid_reaction.value.status_code == 400

        liked = await set_reaction(created.id, CommentReactionUpdate(value=1), other, db)
        repeated = await set_reaction(created.id, CommentReactionUpdate(value=1), other, db)
        disliked = await set_reaction(created.id, CommentReactionUpdate(value=-1), other, db)
        assert (liked["likes_count"], liked["dislikes_count"]) == (1, 0)
        assert repeated == liked
        assert (disliked["likes_count"], disliked["dislikes_count"]) == (0, 1)
        assert await db.scalar(select(func.count(CommentReaction.id))) == 1

        await remove_reaction(created.id, other, db)
        comment = await db.get(Comment, created.id)
        assert (comment.likes_count, comment.dislikes_count) == (0, 0)

        await delete_comment(created.id, owner, db)
        await db.refresh(comment)
        assert comment.is_deleted is True
        assert comment.text == ""
        with pytest.raises(HTTPException) as deleted_edit:
            await edit_comment(created.id, CommentUpdate(text="restored"), owner, db)
        assert deleted_edit.value.status_code == 409
        with pytest.raises(HTTPException) as deleted_reaction:
            await set_reaction(created.id, CommentReactionUpdate(value=1), other, db)
        assert deleted_reaction.value.status_code == 404
    finally:
        await db.close()
        await engine.dispose()
