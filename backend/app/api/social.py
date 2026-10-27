from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.security import decode_token
from app.database.session import get_db
from app.models.models import Chapter, Comment, CommentReaction, LogicalChapter, SourceRelease, Title, User, UserReadProgress
from app.schemas.schemas import CommentCreate, CommentReactionUpdate, CommentResponse, CommentUpdate
from app.services.cover_urls import public_cover_url
from app.services.content_moderation import public_title_clause
from app.services.storage import absolute_media_url

router = APIRouter()
optional_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/users/login", auto_error=False)


async def optional_user_id(token: Optional[str] = Depends(optional_oauth2)) -> Optional[int]:
    if not token:
        return None
    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        return None
    try:
        return int(payload.get("sub"))
    except (TypeError, ValueError):
        return None


def _response(comment: Comment, username: str, avatar: str | None = None, avatar_frame: str | None = None, my_reaction: Optional[int] = None, replies=None):
    return CommentResponse(
        id=comment.id, title_id=comment.title_id, logical_chapter_id=comment.logical_chapter_id,
        user_id=comment.user_id, username=username, avatar=absolute_media_url(avatar), avatar_frame=avatar_frame,
        text="" if comment.is_deleted else comment.text, parent_id=comment.parent_id,
        likes_count=comment.likes_count or 0, dislikes_count=comment.dislikes_count or 0,
        score=(comment.likes_count or 0) - (comment.dislikes_count or 0),
        my_reaction=my_reaction, is_spoiler=comment.is_spoiler,
        is_deleted=comment.is_deleted, edited_at=comment.edited_at,
        created_at=comment.created_at, replies=replies or [],
    )


async def _list_comments(db: AsyncSession, target_filter, sort: str, user_id: Optional[int]):
    order = (Comment.likes_count - Comment.dislikes_count).desc() if sort == "popular" else Comment.created_at.desc()
    roots = (await db.execute(select(Comment, User.username, User.avatar, User.active_avatar_frame).join(User)
        .where(target_filter, Comment.parent_id.is_(None)).order_by(order, Comment.created_at.desc()))).all()
    if not roots:
        return []
    root_ids = [comment.id for comment, _, _, _ in roots]
    reply_rows = (await db.execute(select(Comment, User.username, User.avatar, User.active_avatar_frame).join(User)
        .where(Comment.parent_id.in_(root_ids)).order_by(Comment.created_at.asc()))).all()
    ids = root_ids + [c.id for c, _, _, _ in reply_rows]
    reactions = {}
    if user_id:
        user_reactions = (await db.execute(select(CommentReaction).where(
            CommentReaction.user_id == user_id, CommentReaction.comment_id.in_(ids)))).scalars()
        reactions = {r.comment_id: r.value for r in user_reactions}
    by_parent = {}
    for reply, username, avatar, avatar_frame in reply_rows:
        by_parent.setdefault(reply.parent_id, []).append(_response(reply, username, avatar, avatar_frame, reactions.get(reply.id)))
    return [_response(c, username, avatar, avatar_frame, reactions.get(c.id), by_parent.get(c.id)) for c, username, avatar, avatar_frame in roots]


@router.get("/titles/{title_id}/comments", response_model=list[CommentResponse])
async def get_title_comments(title_id: int, sort: Literal["newest", "popular"] = "newest",
                             user_id: Optional[int] = Depends(optional_user_id), db: AsyncSession = Depends(get_db)):
    if not await db.scalar(select(Title.id).where(Title.id == title_id, public_title_clause())):
        raise HTTPException(404, "Тайтл не найден")
    return await _list_comments(db, Comment.title_id == title_id, sort, user_id)


# The reader addresses a chapter the way the catalogue handed it over: a legacy
# `chapters` row by its own id, and every other release by minus its release id.
# Only a fraction of the catalogue has a legacy row, so resolving both to the
# logical chapter is what lets the other 98% be discussed at all -- and it is
# also the answer readers expect, since a chapter is one discussion no matter
# whose translation of it they happen to be reading.
async def _logical_chapter_id(db: AsyncSession, chapter_id: int) -> Optional[int]:
    if chapter_id > 0:
        return await db.scalar(
            select(Chapter.logical_chapter_id).join(Title).where(
                Chapter.id == chapter_id, public_title_clause(),
            )
        )
    return await db.scalar(
        select(SourceRelease.logical_chapter_id)
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .join(Title, Title.id == LogicalChapter.title_id)
        .where(SourceRelease.id == -chapter_id, public_title_clause())
    )


@router.get("/chapters/{chapter_id}/comments", response_model=list[CommentResponse])
async def get_chapter_comments(chapter_id: int, sort: Literal["newest", "popular"] = "newest",
                               user_id: Optional[int] = Depends(optional_user_id), db: AsyncSession = Depends(get_db)):
    logical_id = await _logical_chapter_id(db, chapter_id)
    if logical_id is None:
        return []
    return await _list_comments(db, Comment.logical_chapter_id == logical_id, sort, user_id)


@router.get("/chapters/{chapter_id}/comments/count")
async def get_chapter_comment_count(chapter_id: int, db: AsyncSession = Depends(get_db)):
    """How big the discussion is, for the reader's badge, without fetching it.

    Counts every row the thread would show, tombstones of deleted comments
    included -- they stay in the list to hold their replies, and the section
    counts them too, so leaving them out here would make the badge drop by
    itself the moment the reader opened the panel.
    """
    logical_id = await _logical_chapter_id(db, chapter_id)
    if logical_id is None:
        # A chapter nobody has is an empty discussion, not an error -- the
        # listing above answers the same way.
        return {"count": 0}
    count = await db.scalar(select(func.count(Comment.id)).where(
        Comment.logical_chapter_id == logical_id))
    return {"count": count or 0}


async def _create_comment(db, user, data, title_id=None, logical_chapter_id=None):
    text = data.text.strip()
    if not text:
        raise HTTPException(422, "Комментарий не может быть пустым")
    target_model, target_id = (Title, title_id) if title_id is not None else (LogicalChapter, logical_chapter_id)
    if target_id is None or not await db.scalar(select(target_model.id).where(target_model.id == target_id)):
        raise HTTPException(404, "Объект обсуждения не найден")
    if data.parent_id is not None:
        parent = await db.get(Comment, data.parent_id)
        if not parent or parent.is_deleted or parent.parent_id is not None or parent.title_id != title_id or parent.logical_chapter_id != logical_chapter_id:
            raise HTTPException(400, "Ответ разрешён только на корневой комментарий этого обсуждения")
    comment = Comment(title_id=title_id, logical_chapter_id=logical_chapter_id, user_id=user.id,
                      text=text, parent_id=data.parent_id, is_spoiler=data.is_spoiler)
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return _response(comment, user.username, user.avatar, user.active_avatar_frame)


@router.post("/titles/{title_id}/comments", response_model=CommentResponse, status_code=201)
async def add_title_comment(title_id: int, data: CommentCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not await db.scalar(select(Title.id).where(Title.id == title_id, public_title_clause())):
        raise HTTPException(404, "Тайтл не найден")
    return await _create_comment(db, user, data, title_id=title_id)


@router.post("/chapters/{chapter_id}/comments", response_model=CommentResponse, status_code=201)
async def add_chapter_comment(chapter_id: int, data: CommentCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await _create_comment(db, user, data, logical_chapter_id=await _logical_chapter_id(db, chapter_id))


@router.patch("/comments/{comment_id}", response_model=CommentResponse)
async def edit_comment(comment_id: int, data: CommentUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    text = data.text.strip()
    if not text:
        raise HTTPException(422, "Комментарий не может быть пустым")
    comment = await db.scalar(select(Comment).where(Comment.id == comment_id).with_for_update())
    if not comment:
        raise HTTPException(404, "Комментарий не найден")
    if comment.user_id != user.id:
        raise HTTPException(403, "Можно редактировать только свой комментарий")
    if comment.is_deleted:
        raise HTTPException(409, "Комментарий удалён")
    comment.text, comment.is_spoiler, comment.edited_at = text, data.is_spoiler, datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(comment)
    return _response(comment, user.username, user.avatar, user.active_avatar_frame)


@router.delete("/comments/{comment_id}", status_code=204)
async def delete_comment(comment_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    comment = await db.scalar(select(Comment).where(Comment.id == comment_id).with_for_update())
    if not comment:
        raise HTTPException(404, "Комментарий не найден")
    if comment.user_id != user.id and not user.is_admin:
        raise HTTPException(403, "Нет прав на удаление")
    comment.is_deleted, comment.text = True, ""
    await db.commit()


@router.put("/comments/{comment_id}/reaction")
async def set_reaction(comment_id: int, data: CommentReactionUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if data.value not in (-1, 1):
        raise HTTPException(400, "Реакция должна быть 1 или -1")
    comment = await db.scalar(select(Comment).where(Comment.id == comment_id).with_for_update())
    if not comment or comment.is_deleted:
        raise HTTPException(404, "Комментарий не найден")
    reaction = await db.scalar(select(CommentReaction).where(CommentReaction.user_id == user.id, CommentReaction.comment_id == comment_id))
    if reaction and reaction.value == data.value:
        await db.commit()
        return {"comment_id": comment_id, "value": data.value, "likes_count": comment.likes_count or 0, "dislikes_count": comment.dislikes_count or 0}
    if reaction:
        if reaction.value == 1:
            comment.likes_count = max(0, (comment.likes_count or 0) - 1)
        else:
            comment.dislikes_count = max(0, (comment.dislikes_count or 0) - 1)
        reaction.value = data.value
    else:
        db.add(CommentReaction(user_id=user.id, comment_id=comment_id, value=data.value))
    await db.flush()
    counts = (await db.execute(select(
        func.count(CommentReaction.id).filter(CommentReaction.value == 1),
        func.count(CommentReaction.id).filter(CommentReaction.value == -1),
    ).where(CommentReaction.comment_id == comment_id))).one()
    comment.likes_count, comment.dislikes_count = counts
    await db.commit()
    return {"comment_id": comment_id, "value": data.value, "likes_count": comment.likes_count, "dislikes_count": comment.dislikes_count}


@router.delete("/comments/{comment_id}/reaction", status_code=204)
async def remove_reaction(comment_id: int, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    comment = await db.scalar(select(Comment).where(Comment.id == comment_id).with_for_update())
    reaction = await db.scalar(select(CommentReaction).where(CommentReaction.user_id == user.id, CommentReaction.comment_id == comment_id))
    if not reaction:
        return
    await db.delete(reaction)
    await db.flush()
    counts = (await db.execute(select(
        func.count(CommentReaction.id).filter(CommentReaction.value == 1),
        func.count(CommentReaction.id).filter(CommentReaction.value == -1),
    ).where(CommentReaction.comment_id == comment_id))).one()
    if comment:
        comment.likes_count, comment.dislikes_count = counts
    await db.commit()


@router.get("/feed")
async def get_feed(limit: int = 50, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(
        select(Chapter, Title.title, Title.cover_image)
        .join(Title)
        .where(public_title_clause())
        .order_by(Chapter.created_at.desc())
        .limit(limit)
    )).all()
    return [{"chapter_id": c.id, "chapter_number": c.chapter_number, "title_id": c.title_id, "title_name": name,
             "cover_image": public_cover_url(cover), "translator": c.translator, "created_at": c.created_at.isoformat() if c.created_at else None}
            for c, name, cover in rows]


@router.get("/top-users")
async def get_top_users(limit: int = 20, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(User.id, User.username, User.avatar, User.rating).order_by(User.rating.desc()).limit(limit))).all()
    return [{"id": r[0], "username": r[1], "avatar": r[2], "rating": r[3]} for r in rows]


@router.get("/active-readers")
async def get_active_readers(limit: int = 15, db: AsyncSession = Depends(get_db)):
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    rows = (await db.execute(select(User.id, User.username, func.count(UserReadProgress.id)).join(UserReadProgress)
        .where(UserReadProgress.read_at >= week_ago).group_by(User.id, User.username)
        .order_by(func.count(UserReadProgress.id).desc()).limit(limit))).all()
    return [{"id": r[0], "username": r[1], "chapters_read": r[2]} for r in rows]
