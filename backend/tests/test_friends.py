from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import friends, profile_stats
from app.models.models import Base, Friendship, Genre, Title, TitleGenre, User, UserLibrary
from app.schemas.schemas import FriendCompareResponse, FriendRequestsResponse


async def make_db():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)()


async def add_users(db):
    alice = User(
        username="Alice", email="alice@example.com", hashed_password="unused",
        profile_is_public=True,
    )
    bob = User(
        username="Bob", email="bob@example.com", hashed_password="unused",
        profile_is_public=True, active_avatar_frame="crimson-roses",
    )
    private = User(
        username="Hidden", email="hidden@example.com", hashed_password="unused",
        profile_is_public=False,
    )
    inactive = User(
        username="Inactive", email="inactive@example.com", hashed_password="unused",
        profile_is_public=True, is_active=False,
    )
    db.add_all([alice, bob, private, inactive])
    await db.commit()
    return alice, bob, private, inactive


@pytest.mark.asyncio
async def test_search_only_returns_public_active_readers_and_relationships():
    engine, db = await make_db()
    try:
        alice, bob, _private, _inactive = await add_users(db)
        # Validation normally rejects a one-character HTTP query; direct calls
        # hit the same explicit guard so the service remains safe in tests/jobs.
        with pytest.raises(HTTPException) as error:
            await friends.search_readers("b", 12, alice, db, None)
        assert error.value.status_code == 422

        result = await friends.search_readers("bo", 12, alice, db, None)
        assert [(item["user"]["username"], item["relationship"]) for item in result] == [("Bob", "none")]
        assert result[0]["user"]["avatar_frame"] == "crimson-roses"
        # Private readers are discoverable only by an exact username, so a
        # friend can invite them without turning search into an account index.
        assert await friends.search_readers("hid", 12, alice, db, None) == []
        exact_private = await friends.search_readers("hidden", 12, alice, db, None)
        assert [(item["user"]["username"], item["user"]["is_public"]) for item in exact_private] == [("Hidden", False)]
        assert await friends.search_readers("ina", 12, alice, db, None) == []
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_crossed_request_auto_accepts_one_canonical_pair():
    engine, db = await make_db()
    try:
        alice, bob, _private, _inactive = await add_users(db)

        sent = await friends.send_friend_request("bob", alice, db)
        assert sent["relationship"] == "outgoing"
        rows = (await db.execute(Friendship.__table__.select())).all()
        assert len(rows) == 1
        assert rows[0].user_low_id == min(alice.id, bob.id)
        assert rows[0].user_high_id == max(alice.id, bob.id)

        accepted = await friends.send_friend_request("ALICE", bob, db)
        assert accepted["relationship"] == "friends"
        assert accepted["friends_since"] is not None
        rows = (await db.execute(Friendship.__table__.select())).all()
        assert len(rows) == 1
        assert rows[0].status == "accepted"

        summary = await friends.friends_summary(alice, db)
        assert summary == {"friends_count": 1, "incoming_count": 0, "outgoing_count": 0}
        with pytest.raises(HTTPException) as duplicate:
            await friends.send_friend_request("bob", alice, db)
        assert duplicate.value.status_code == 409
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_request_inbox_accept_decline_and_unfriend():
    engine, db = await make_db()
    try:
        alice, bob, private, _inactive = await add_users(db)
        await friends.send_friend_request("bob", alice, db)

        bob_box = FriendRequestsResponse.model_validate(await friends.list_friend_requests(bob, db, None))
        assert [item.user.username for item in bob_box.incoming] == ["Alice"]
        assert bob_box.outgoing == []
        relation = await friends.get_relationship("alice", bob, db)
        assert relation["relationship"] == "incoming"

        accepted = await friends.accept_friend_request("alice", bob, db)
        assert accepted["relationship"] == "friends"
        listed = await friends.list_friends(alice, db, None)
        assert [item["user"]["username"] for item in listed] == ["Bob"]
        assert listed[0]["user"]["avatar_frame"] == "crimson-roses"

        response = await friends.remove_friend("bob", alice, db)
        assert response.status_code == 204
        assert (await friends.friends_summary(alice, db))["friends_count"] == 0

        # Friendship requests do not expose reading data, so an exact private
        # username can receive one without publishing the profile.
        await friends.send_friend_request("hidden", alice, db)
        deleted = await friends.delete_friend_request("alice", private, db)
        assert deleted.status_code == 204
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_compare_requires_friendship_and_masks_each_private_section(monkeypatch):
    engine, db = await make_db()
    try:
        alice, bob, _private, _inactive = await add_users(db)
        action = Genre(name="Action", name_ru="Экшен", slug="action", kind="genre")
        shared = Title(mangadex_id="shared", title="Shared")
        only_alice = Title(mangadex_id="alice-only", title="Alice only")
        db.add_all([action, shared, only_alice])
        await db.flush()
        db.add_all([
            UserLibrary(user_id=alice.id, title_id=shared.id, status="reading"),
            UserLibrary(user_id=alice.id, title_id=only_alice.id, status="completed"),
            UserLibrary(user_id=bob.id, title_id=shared.id, status="reading"),
            TitleGenre(title_id=shared.id, genre_id=action.id),
            TitleGenre(title_id=only_alice.id, genre_id=action.id),
        ])
        await db.commit()
        monkeypatch.setattr(profile_stats, "utc_today", lambda: date(2026, 10, 7))

        with pytest.raises(HTTPException) as not_friends:
            await friends.compare_with_friend("bob", alice, db, None)
        assert not_friends.value.status_code == 404
        await friends.send_friend_request("bob", alice, db)
        await friends.accept_friend_request("alice", bob, db)

        visible = FriendCompareResponse.model_validate(
            await friends.compare_with_friend("bob", alice, db, None)
        )
        assert visible.friend.user.can_view_library is True
        assert visible.shared_titles == 1
        assert visible.shared_genres == ["Экшен"]
        assert visible.friend.snapshot.titles_in_library == 1
        assert visible.friend.snapshot.favorite_genre == "Экшен"

        bob.profile_show_library = False
        bob.profile_show_genres = False
        bob.profile_show_activity = False
        bob.profile_show_ratings = False
        await db.commit()
        masked = FriendCompareResponse.model_validate(
            await friends.compare_with_friend("bob", alice, db, None)
        )
        assert masked.friend.user.can_view_library is False
        assert masked.friend.snapshot.model_dump() == {
            "chapters_read": None,
            "titles_in_library": None,
            "average_rating": None,
            "favorite_genre": None,
        }
        assert masked.shared_titles is None
        assert masked.shared_genres is None

        bob.profile_is_public = False
        await db.commit()
        fully_private = await friends.compare_with_friend("bob", alice, db, None)
        assert fully_private["friend"]["snapshot"]["titles_in_library"] is None
    finally:
        await db.close()
        await engine.dispose()
