"""Database-backed avatar-frame catalogue and Libra purchases."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import AvatarFrame, User, UserAvatarFrame, WalletBalance, WalletEntry, WalletOperation
from app.services.wallet import total_balance

SEED_PATH = Path(__file__).resolve().parent.parent / "data" / "avatar_frames.json"


class UnknownFrameError(LookupError): pass
class AlreadyOwnedError(ValueError): pass
class InsufficientBalanceError(ValueError): pass


def _is_on_sale(item: AvatarFrame, moment: datetime) -> bool:
    return (
        item.status == "active"
        and (item.starts_at is None or item.starts_at <= moment)
        and (item.ends_at is None or item.ends_at > moment)
    )


def _serialize(item: AvatarFrame, owned: set[str], active_slug: str | None) -> dict:
    return {
        "slug": item.slug,
        "name_ru": item.name_ru,
        "name_en": item.name_en,
        "description_ru": item.description_ru,
        "description_en": item.description_en,
        "price": item.price,
        "rarity": item.rarity,
        "owned": item.slug in owned,
        "active": item.slug == active_slug,
    }


async def seed_avatar_frames(db: AsyncSession) -> int:
    """Insert missing built-ins without overwriting database-managed products."""
    definitions = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    slugs = [item["slug"] for item in definitions]
    existing = set((await db.scalars(select(AvatarFrame.slug).where(AvatarFrame.slug.in_(slugs)))).all())
    for definition in definitions:
        if definition["slug"] not in existing:
            db.add(AvatarFrame(**definition))
    await db.flush()
    return len(slugs) - len(existing)


async def frame_shop(db: AsyncSession, user_id: int) -> dict:
    owned = set((await db.scalars(select(UserAvatarFrame.frame_slug).where(UserAvatarFrame.user_id == user_id))).all())
    user = await db.get(User, user_id)
    balance = await db.get(WalletBalance, user_id)
    moment = datetime.now(timezone.utc)
    available = (
        AvatarFrame.status == "active",
        or_(AvatarFrame.starts_at.is_(None), AvatarFrame.starts_at <= moment),
        or_(AvatarFrame.ends_at.is_(None), AvatarFrame.ends_at > moment),
    )
    visibility = or_(and_(*available), AvatarFrame.slug.in_(owned)) if owned else and_(*available)
    items = (await db.scalars(
        select(AvatarFrame).where(visibility).order_by(AvatarFrame.sort_order, AvatarFrame.slug)
    )).all()
    return {"balance": total_balance(balance), "active_frame": user.active_avatar_frame if user else None,
            "items": [_serialize(item, owned, user.active_avatar_frame if user else None) for item in items]}


async def purchase_frame(db: AsyncSession, user_id: int, slug: str) -> dict:
    item = await db.scalar(select(AvatarFrame).where(AvatarFrame.slug == slug).with_for_update())
    if item is None or not _is_on_sale(item, datetime.now(timezone.utc)): raise UnknownFrameError(slug)
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if await db.scalar(select(UserAvatarFrame.id).where(UserAvatarFrame.user_id == user_id, UserAvatarFrame.frame_slug == slug)):
        raise AlreadyOwnedError(slug)
    balance = await db.get(WalletBalance, user_id)
    if total_balance(balance) < item.price: raise InsufficientBalanceError(slug)
    moment = datetime.now(timezone.utc)
    remaining = item.price
    postings: list[WalletEntry] = []
    # Promotional value expires in usefulness first; paid Libra is preserved for refunds.
    for bucket, field in (("bonus", "bonus_balance"), ("earned", "earned_balance"), ("purchased", "purchased_balance")):
        available = getattr(balance, field)
        spent = min(available, remaining)
        if spent:
            setattr(balance, field, available - spent)
            postings.append(WalletEntry(bucket=bucket, amount=-spent, created_at=moment))
            remaining -= spent
        if not remaining: break
    balance.updated_at = moment
    operation = WalletOperation(user_id=user_id, kind="purchase", idempotency_key=f"avatar-frame:{user_id}:{slug}",
        reference_type="avatar_frame", reference_id=slug,
        details={"name_ru": item.name_ru, "name_en": item.name_en, "price": item.price},
        balance_after=total_balance(balance), created_at=moment, entries=postings)
    db.add(operation)
    await db.flush()
    db.add(UserAvatarFrame(user_id=user_id, frame_slug=slug, operation_id=operation.id, acquired_at=moment))
    user.active_avatar_frame = slug
    await db.flush()
    return await frame_shop(db, user_id)


async def equip_frame(db: AsyncSession, user_id: int, slug: str | None) -> dict:
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if slug is not None:
        if await db.get(AvatarFrame, slug) is None: raise UnknownFrameError(slug)
        owned = await db.scalar(select(UserAvatarFrame.id).where(UserAvatarFrame.user_id == user_id, UserAvatarFrame.frame_slug == slug))
        if not owned: raise PermissionError(slug)
    user.active_avatar_frame = slug
    await db.flush()
    return await frame_shop(db, user_id)
