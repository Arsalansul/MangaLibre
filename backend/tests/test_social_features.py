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
    get_chapter_comment_count,
    get_chapter_comments,
    add_title_comment,
    delete_comment,
    edit_comment,
    remove_reaction,
    set_reaction,
)
from app.main import app
from app.models.models import (
    Base,
    Chapter,
    Comment,
    CommentReaction,
    LogicalChapter,
    SourceRelease,
    Title,
    User,
    UserFavorite,
    UserRating,
)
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
    owner.avatar = f"/api/uploads/users/{owner.id}/avatar/avatar.webp"
    owner.active_avatar_frame = "binding"
    # One chapter, two translations of it -- deliberately in different
    # languages, because the thread hangs off the logical chapter and is
    # shared by every release of it whatever language each one is in. A
    # legacy row the reader addresses by its own id, and a release-only one
    # it addresses by minus the release id.
    logical = LogicalChapter(title_id=title.id, chapter_number="1")
    db.add(logical)
    await db.flush()
    chapter = Chapter(mangadex_id="chapter-1", title_id=title.id, chapter_number="1",
                      logical_chapter_id=logical.id)
    db.add(chapter)
    await db.flush()
    db.add(SourceRelease(logical_chapter_id=logical.id, source_key="legacy",
                         source_chapter_id="c1", language="en",
                         legacy_chapter_id=chapter.id))
    release_only = SourceRelease(logical_chapter_id=logical.id, source_key="team",
                                 source_chapter_id="c1-team", language="ru")
    db.add(release_only)
    await db.commit()
    return engine, db, owner, other, title, chapter, release_only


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
    engine, db, owner, other, title, _, _release = await _social_session()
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
    engine, db, owner, other, title, _, _release = await _social_session()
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
async def test_chapter_comments_are_shared_by_every_release_of_the_chapter() -> None:
    """The reader addresses whichever translation it is showing; the discussion
    belongs to the chapter. A release with no legacy row used to 404 on POST."""
    engine, db, owner, _, _title, chapter, release_only = await _social_session()
    try:
        from_release = await add_chapter_comment(
            -release_only.id, CommentCreate(text="read the team's version"), owner, db)
        from_legacy = await add_chapter_comment(
            chapter.id, CommentCreate(text="read the other one"), owner, db)
        assert from_release.logical_chapter_id == from_legacy.logical_chapter_id
        assert from_release.avatar and from_release.avatar.endswith("/api/uploads/users/1/avatar/avatar.webp")
        assert from_release.avatar_frame == "binding"

        # Either address reaches the same thread.
        for chapter_id in (chapter.id, -release_only.id):
            thread = await get_chapter_comments(chapter_id, "newest", owner.id, db)
            assert {c.text for c in thread} == {"read the team's version", "read the other one"}
            assert all(comment.avatar and comment.avatar.endswith("/api/uploads/users/1/avatar/avatar.webp") for comment in thread)
            assert all(comment.avatar_frame == "binding" for comment in thread)

        # A chapter nobody has, rather than an exception.
        assert await get_chapter_comments(-999999, "newest", None, db) == []
        with pytest.raises(HTTPException) as missing:
            await add_chapter_comment(-999999, CommentCreate(text="nowhere"), owner, db)
        assert missing.value.status_code == 404
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_comment_replies_must_be_one_level_and_match_target() -> None:
    engine, db, owner, _, title, chapter, _release = await _social_session()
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
    engine, db, owner, other, title, _, _release = await _social_session()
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


@pytest.mark.asyncio
async def test_chapter_comment_count_matches_the_thread_it_stands_for() -> None:
    """The reader's badge is drawn before the thread is fetched, so the number
    it shows has to be the number the thread will show -- tombstones and all."""
    engine, db, owner, _, _title, chapter, release_only = await _social_session()
    try:
        assert await get_chapter_comment_count(chapter.id, db) == {"count": 0}

        root = await add_chapter_comment(chapter.id, CommentCreate(text="first"), owner, db)
        await add_chapter_comment(
            -release_only.id, CommentCreate(text="reply", parent_id=root.id), owner, db)
        gone = await add_chapter_comment(chapter.id, CommentCreate(text="regret"), owner, db)

        # Either address answers for the same discussion, and agrees with the
        # section's own tally of roots plus replies.
        for chapter_id in (chapter.id, -release_only.id):
            thread = await get_chapter_comments(chapter_id, "newest", owner.id, db)
            shown = sum(1 + len(c.replies) for c in thread)
            assert await get_chapter_comment_count(chapter_id, db) == {"count": shown} == {"count": 3}

        # A deleted comment stays in the list as a tombstone, so it stays in
        # the count -- otherwise the badge would drop when the panel opened.
        await delete_comment(gone.id, owner, db)
        thread = await get_chapter_comments(chapter.id, "newest", owner.id, db)
        assert sum(1 + len(c.replies) for c in thread) == 3
        assert await get_chapter_comment_count(chapter.id, db) == {"count": 3}

        # A chapter nobody has, rather than an exception.
        assert await get_chapter_comment_count(-999999, db) == {"count": 0}
        assert await get_chapter_comment_count(999999, db) == {"count": 0}
    finally:
        await db.close()
        await engine.dispose()
