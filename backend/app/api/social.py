from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from typing import List, Optional
from datetime import datetime

from app.database.session import get_db
from app.core.auth import get_current_user
from app.models.models import User, Comment, Title, UserLibrary, UserReadProgress, Chapter
from app.schemas.schemas import CommentCreate, CommentResponse

router = APIRouter()


@router.get("/titles/{title_id}/comments", response_model=List[CommentResponse])
async def get_comments(title_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Comment, User.username)
        .join(User, Comment.user_id == User.id)
        .where(
            and_(
                Comment.title_id == title_id,
                Comment.parent_id.is_(None),
            )
        )
        .order_by(Comment.created_at.desc())
    )
    rows = result.all()

    comments = []
    for comment, username in rows:
        comments.append(
            CommentResponse(
                id=comment.id,
                title_id=comment.title_id,
                user_id=comment.user_id,
                text=comment.text,
                parent_id=comment.parent_id,
                likes_count=comment.likes_count,
                created_at=comment.created_at,
                username=username,
            )
        )
    return comments


@router.post("/titles/{title_id}/comments", response_model=CommentResponse, status_code=201)
async def add_comment(
    title_id: int,
    data: CommentCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if data.title_id != title_id:
        raise HTTPException(status_code=400, detail="Несоответствие title_id")

    # Check title exists
    title_result = await db.execute(select(Title).where(Title.id == title_id))
    if not title_result.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    comment = Comment(
        title_id=title_id,
        user_id=current_user.id,
        text=data.text,
        parent_id=data.parent_id,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)

    return CommentResponse(
        id=comment.id,
        title_id=comment.title_id,
        user_id=comment.user_id,
        text=comment.text,
        parent_id=comment.parent_id,
        likes_count=comment.likes_count,
        created_at=comment.created_at,
        username=current_user.username,
    )


@router.delete("/comments/{comment_id}", status_code=204)
async def delete_comment(
    comment_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Comment).where(Comment.id == comment_id))
    comment = result.scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Комментарий не найден")

    if comment.user_id != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Нет прав на удаление")

    await db.delete(comment)
    await db.commit()


@router.get("/feed")
async def get_feed(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    """Лента обновлений: последние добавленные главы"""
    result = await db.execute(
        select(Chapter, Title.title, Title.cover_image)
        .join(Title, Chapter.title_id == Title.id)
        .order_by(Chapter.created_at.desc())
        .limit(limit)
    )
    rows = result.all()

    feed = []
    for chapter, title_name, cover in rows:
        feed.append({
            "chapter_id": chapter.id,
            "chapter_number": chapter.chapter_number,
            "title_id": chapter.title_id,
            "title_name": title_name,
            "cover_image": cover,
            "translator": chapter.translator,
            "created_at": chapter.created_at.isoformat() if chapter.created_at else None,
        })
    return feed


@router.get("/top-users")
async def get_top_users(limit: int = 20, db: AsyncSession = Depends(get_db)):
    """Топ пользователей по рейтингу"""
    result = await db.execute(
        select(User.id, User.username, User.avatar, User.rating)
        .order_by(User.rating.desc())
        .limit(limit)
    )
    rows = result.all()
    return [
        {"id": row[0], "username": row[1], "avatar": row[2], "rating": row[3]}
        for row in rows
    ]


@router.get("/active-readers")
async def get_active_readers(limit: int = 15, db: AsyncSession = Depends(get_db)):
    """Самые активные читатели за неделю"""
    from datetime import timedelta
    week_ago = datetime.utcnow() - timedelta(days=7)

    result = await db.execute(
        select(
            User.id,
            User.username,
            func.count(UserReadProgress.id).label("chapters_read"),
        )
        .join(UserReadProgress, User.id == UserReadProgress.user_id)
        .where(UserReadProgress.read_at >= week_ago)
        .group_by(User.id, User.username)
        .order_by(func.count(UserReadProgress.id).desc())
        .limit(limit)
    )
    rows = result.all()
    return [
        {"id": row[0], "username": row[1], "chapters_read": row[2]}
        for row in rows
    ]
