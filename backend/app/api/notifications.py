from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.database.session import get_db
from app.models.models import User
from app.schemas.schemas import NotificationFeed
from app.services.notifications import (
    mark_all_notifications_read,
    mark_notification_read,
    notification_feed,
)

router = APIRouter()


@router.get("/", response_model=NotificationFeed)
async def get_notifications(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await notification_feed(db, current_user.id)


@router.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
async def read_all_notifications(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await mark_all_notifications_read(db, current_user.id)


@router.post("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_notification(
    notification_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await mark_notification_read(db, current_user.id, notification_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Уведомление не найдено")
