from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.profile_stats import build_profile_stats
from app.core.auth import get_current_user
from app.database.session import get_db
from app.models.models import Friendship, User, UserLibrary
from app.schemas.schemas import (
    FriendCompareResponse,
    FriendItem,
    FriendRelationshipResponse,
    FriendRequestsResponse,
    FriendSearchItem,
    FriendsSummaryResponse,
)
from app.services.storage import StorageBackend, absolute_media_url, get_storage

router = APIRouter()


def _pair_ids(first_id: int, second_id: int) -> tuple[int, int]:
    return (first_id, second_id) if first_id < second_id else (second_id, first_id)


def _pair_filter(first_id: int, second_id: int):
    low_id, high_id = _pair_ids(first_id, second_id)
    return and_(Friendship.user_low_id == low_id, Friendship.user_high_id == high_id)


def _touches(user_id: int):
    return or_(Friendship.user_low_id == user_id, Friendship.user_high_id == user_id)


def _other_id(friendship: Friendship, user_id: int) -> int:
    return friendship.user_high_id if friendship.user_low_id == user_id else friendship.user_low_id


def _card(user: User, storage: StorageBackend) -> dict:
    return {
        "username": user.username,
        "avatar": absolute_media_url(user.avatar, storage),
        "avatar_frame": user.active_avatar_frame,
        "created_at": user.created_at,
        "is_public": bool(user.profile_is_public),
        "can_view_library": bool(user.profile_is_public and user.profile_show_library),
    }


def _relationship(friendship: Friendship | None, current_user_id: int) -> str:
    if friendship is None:
        return "none"
    if friendship.status == "accepted":
        return "friends"
    return "outgoing" if friendship.requested_by_id == current_user_id else "incoming"


def _relationship_response(friendship: Friendship | None, current_user_id: int) -> dict:
    return {
        "relationship": _relationship(friendship, current_user_id),
        "requested_at": friendship.created_at if friendship and friendship.status == "pending" else None,
        "friends_since": friendship.accepted_at if friendship and friendship.status == "accepted" else None,
    }


async def _find_user(db: AsyncSession, username: str) -> User | None:
    return (await db.execute(select(User).where(
        func.lower(User.username) == username.strip().lower(),
        User.is_active.is_(True),
    ))).scalar_one_or_none()


async def _find_pair(db: AsyncSession, first_id: int, second_id: int) -> Friendship | None:
    return (await db.execute(
        select(Friendship).where(_pair_filter(first_id, second_id))
    )).scalar_one_or_none()


async def _snapshot(user: User, db: AsyncSession, *, viewer_is_self: bool = False) -> dict:
    visible = viewer_is_self or bool(user.profile_is_public)
    stats = await build_profile_stats(user.id, db) if visible else None
    return {
        "chapters_read": (
            stats["summary"]["chapters_read"]
            if stats and (viewer_is_self or user.profile_show_activity) else None
        ),
        "titles_in_library": (
            stats["summary"]["titles_in_library"]
            if stats and (viewer_is_self or user.profile_show_library) else None
        ),
        "average_rating": (
            stats["summary"]["average_rating"]
            if stats and (viewer_is_self or user.profile_show_ratings) else None
        ),
        "favorite_genre": (
            stats["top_genres"][0]["name"]
            if stats and stats["top_genres"] and (viewer_is_self or user.profile_show_genres) else None
        ),
    }


@router.get("", response_model=list[FriendItem])
async def list_friends(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    rows = (await db.execute(
        select(Friendship).where(_touches(current_user.id), Friendship.status == "accepted")
        .order_by(Friendship.accepted_at.desc(), Friendship.id.desc())
    )).scalars().all()
    user_ids = [_other_id(row, current_user.id) for row in rows]
    users = {
        user.id: user for user in (await db.execute(
            select(User).where(User.id.in_(user_ids), User.is_active.is_(True))
        )).scalars().all()
    } if user_ids else {}
    result = []
    for row in rows:
        user = users.get(_other_id(row, current_user.id))
        if user is None:
            continue
        result.append({
            "user": _card(user, storage),
            "friends_since": row.accepted_at or row.created_at,
            "snapshot": await _snapshot(user, db),
        })
    return result


@router.get("/requests", response_model=FriendRequestsResponse)
async def list_friend_requests(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    rows = (await db.execute(
        select(Friendship).where(_touches(current_user.id), Friendship.status == "pending")
        .order_by(Friendship.created_at.desc(), Friendship.id.desc())
    )).scalars().all()
    user_ids = [_other_id(row, current_user.id) for row in rows]
    users = {
        user.id: user for user in (await db.execute(
            select(User).where(User.id.in_(user_ids), User.is_active.is_(True))
        )).scalars().all()
    } if user_ids else {}
    response = {"incoming": [], "outgoing": []}
    for row in rows:
        user = users.get(_other_id(row, current_user.id))
        if user is None:
            continue
        direction = "outgoing" if row.requested_by_id == current_user.id else "incoming"
        response[direction].append({"user": _card(user, storage), "requested_at": row.created_at})
    return response


@router.get("/summary", response_model=FriendsSummaryResponse)
async def friends_summary(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(
        select(Friendship.status, Friendship.requested_by_id, func.count(Friendship.id))
        .where(_touches(current_user.id))
        .group_by(Friendship.status, Friendship.requested_by_id)
    )).all()
    result = {"friends_count": 0, "incoming_count": 0, "outgoing_count": 0}
    for row_status, requester_id, count in rows:
        if row_status == "accepted":
            result["friends_count"] += int(count)
        elif requester_id == current_user.id:
            result["outgoing_count"] += int(count)
        else:
            result["incoming_count"] += int(count)
    return result


@router.get("/search", response_model=list[FriendSearchItem])
async def search_readers(
    q: str = Query(min_length=2, max_length=32),
    limit: int = Query(default=12, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    term = q.strip().lower()
    if len(term) < 2:
        raise HTTPException(status_code=422, detail="Введите не менее двух символов")
    users = (await db.execute(
        select(User).where(
            User.id != current_user.id,
            User.is_active.is_(True),
            or_(
                User.profile_is_public.is_(True),
                func.lower(User.username) == term,
            ),
            func.lower(User.username).like(f"%{term}%"),
        ).order_by(
            (func.lower(User.username) == term).desc(),
            func.lower(User.username).asc(),
        ).limit(limit)
    )).scalars().all()
    if not users:
        return []
    pairs = (await db.execute(
        select(Friendship).where(_touches(current_user.id), or_(
            Friendship.user_low_id.in_([user.id for user in users]),
            Friendship.user_high_id.in_([user.id for user in users]),
        ))
    )).scalars().all()
    by_other_id = {_other_id(pair, current_user.id): pair for pair in pairs}
    return [
        {"user": _card(user, storage), "relationship": _relationship(by_other_id.get(user.id), current_user.id)}
        for user in users
    ]


@router.get("/relationship/{username}", response_model=FriendRelationshipResponse)
async def get_relationship(
    username: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    target = await _find_user(db, username)
    if target is None or target.id == current_user.id:
        raise HTTPException(status_code=404, detail="Читатель не найден")
    friendship = await _find_pair(db, current_user.id, target.id)
    if not target.profile_is_public and friendship is None:
        raise HTTPException(status_code=404, detail="Читатель не найден")
    return _relationship_response(friendship, current_user.id)


@router.post("/requests/{username}", response_model=FriendRelationshipResponse)
async def send_friend_request(
    username: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    target = await _find_user(db, username)
    if target is None:
        raise HTTPException(status_code=404, detail="Читатель не найден")
    if target.id == current_user.id:
        raise HTTPException(status_code=400, detail="Нельзя добавить в друзья самого себя")
    friendship = await _find_pair(db, current_user.id, target.id)
    if friendship is None:
        low_id, high_id = _pair_ids(current_user.id, target.id)
        friendship = Friendship(
            user_low_id=low_id,
            user_high_id=high_id,
            requested_by_id=current_user.id,
            status="pending",
        )
        db.add(friendship)
    elif friendship.status == "accepted":
        raise HTTPException(status_code=409, detail="Вы уже друзья")
    elif friendship.requested_by_id == current_user.id:
        raise HTTPException(status_code=409, detail="Заявка уже отправлена")
    else:
        # A crossed request is an acceptance, not a second row for the pair.
        friendship.status = "accepted"
        friendship.accepted_at = datetime.now(timezone.utc)
    try:
        await db.commit()
    except IntegrityError:
        # The unique canonical pair is the last line of defence when both
        # readers send at the same moment. Re-read the winner instead of
        # leaking a database error to either browser.
        await db.rollback()
        friendship = await _find_pair(db, current_user.id, target.id)
        if friendship is None:
            raise
        if friendship.status == "pending" and friendship.requested_by_id != current_user.id:
            friendship.status = "accepted"
            friendship.accepted_at = datetime.now(timezone.utc)
            await db.commit()
        elif friendship.status == "pending":
            raise HTTPException(status_code=409, detail="Заявка уже отправлена")
        elif friendship.status == "accepted":
            raise HTTPException(status_code=409, detail="Вы уже друзья")
    await db.refresh(friendship)
    return _relationship_response(friendship, current_user.id)


@router.post("/requests/{username}/accept", response_model=FriendRelationshipResponse)
async def accept_friend_request(
    username: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    target = await _find_user(db, username)
    if target is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    friendship = await _find_pair(db, current_user.id, target.id)
    if (
        friendship is None or friendship.status != "pending"
        or friendship.requested_by_id == current_user.id
    ):
        raise HTTPException(status_code=404, detail="Входящая заявка не найдена")
    friendship.status = "accepted"
    friendship.accepted_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(friendship)
    return _relationship_response(friendship, current_user.id)


@router.delete("/requests/{username}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_friend_request(
    username: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    target = await _find_user(db, username)
    friendship = await _find_pair(db, current_user.id, target.id) if target else None
    if friendship is None or friendship.status != "pending":
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    await db.delete(friendship)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{username}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_friend(
    username: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    target = await _find_user(db, username)
    friendship = await _find_pair(db, current_user.id, target.id) if target else None
    if friendship is None or friendship.status != "accepted":
        raise HTTPException(status_code=404, detail="Друг не найден")
    await db.delete(friendship)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/compare/{username}", response_model=FriendCompareResponse)
async def compare_with_friend(
    username: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    target = await _find_user(db, username)
    friendship = await _find_pair(db, current_user.id, target.id) if target else None
    if target is None or friendship is None or friendship.status != "accepted":
        raise HTTPException(status_code=404, detail="Сравнение доступно только друзьям")

    target_snapshot = await _snapshot(target, db)
    me_stats = await build_profile_stats(current_user.id, db)
    friend_stats = await build_profile_stats(target.id, db) if target.profile_is_public else None
    shared_titles = None
    if target.profile_is_public and target.profile_show_library:
        shared_titles = int(await db.scalar(
            select(func.count()).select_from(
                select(UserLibrary.title_id)
                .where(UserLibrary.user_id == current_user.id)
                .intersect(select(UserLibrary.title_id).where(UserLibrary.user_id == target.id))
                .subquery()
            )
        ) or 0)
    shared_genres = None
    if friend_stats is not None and target.profile_show_genres:
        my_genres = {item["slug"]: item["name"] for item in me_stats["top_genres"]}
        friend_genres = {item["slug"] for item in friend_stats["top_genres"]}
        shared_genres = [name for slug, name in my_genres.items() if slug in friend_genres]
    return {
        "me": {
            "user": _card(current_user, storage),
            "snapshot": await _snapshot(current_user, db, viewer_is_self=True),
        },
        "friend": {"user": _card(target, storage), "snapshot": target_snapshot},
        "shared_titles": shared_titles,
        "shared_genres": shared_genres,
    }
