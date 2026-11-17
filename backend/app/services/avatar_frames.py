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
RENDERER_PATH = Path(__file__).resolve().parent.parent / "data" / "avatar_frame_renderers.json"


def _renderer_manifest() -> dict[str, dict]:
    items = json.loads(RENDERER_PATH.read_text(encoding="utf-8"))
    return {item["key"]: item for item in items}


class UnknownFrameError(LookupError): pass
class AlreadyOwnedError(ValueError): pass
class InsufficientBalanceError(ValueError): pass
class UnsupportedRendererError(ValueError): pass
class FrameAlreadyExistsError(ValueError): pass


def _is_on_sale(item: AvatarFrame, moment: datetime) -> bool:
    return (
        item.status == "active"
        and (item.starts_at is None or item.starts_at <= moment)
        and (item.ends_at is None or item.ends_at > moment)
    )


def _serialize(item: AvatarFrame, owned: set[str], active_slug: str | None) -> dict:
    return {
        "slug": item.slug,
        "render_key": item.render_key,
        "render_version": item.render_version,
        "asset_hash": item.asset_hash,
        "name_ru": item.name_ru,
        "name_en": item.name_en,
        "description_ru": item.description_ru,
        "description_en": item.description_en,
        "price": item.price,
        "rarity": item.rarity,
        "owned": item.slug in owned,
        "active": item.slug == active_slug,
    }


def serialize_admin_frame(item: AvatarFrame) -> dict:
    return {field: getattr(item, field) for field in (
        "slug", "render_key", "render_version", "asset_hash",
        "name_ru", "name_en", "description_ru", "description_en",
        "price", "rarity", "status", "sort_order",
    )}


async def admin_frame_catalog(db: AsyncSession) -> list[dict]:
    items = (await db.scalars(select(AvatarFrame).order_by(AvatarFrame.sort_order, AvatarFrame.slug))).all()
    return [serialize_admin_frame(item) for item in items]


async def admin_renderer_catalog(db: AsyncSession) -> list[dict]:
    registered = set((await db.scalars(select(AvatarFrame.render_key))).all())
    return [
        {
            "key": key, "version": item["version"], "kind": item["kind"],
            "asset_hash": item.get("asset_hash"), "registered": key in registered,
        }
        for key, item in _renderer_manifest().items()
    ]


async def create_admin_frame(db: AsyncSession, values: dict) -> dict:
    key = values.pop("render_key")
    renderer = _renderer_manifest().get(key)
    if renderer is None:
        raise UnsupportedRendererError(key)
    if await db.get(AvatarFrame, key) is not None:
        raise FrameAlreadyExistsError(key)
    item = AvatarFrame(
        slug=key, render_key=key, render_version=renderer["version"],
        asset_hash=renderer.get("asset_hash"), status="draft", **values,
    )
    db.add(item)
    await db.flush()
    return serialize_admin_frame(item)


async def update_admin_frame(db: AsyncSession, slug: str, values: dict) -> dict:
    item = await db.scalar(select(AvatarFrame).where(AvatarFrame.slug == slug).with_for_update())
    if item is None:
        raise UnknownFrameError(slug)
    for field, value in values.items():
        if isinstance(value, str) and field.startswith(("name_", "description_")):
            value = value.strip()
        setattr(item, field, value)
    item.updated_at = datetime.now(timezone.utc)
    await db.flush()
    return serialize_admin_frame(item)


async def seed_avatar_frames(db: AsyncSession) -> int:
    """Insert missing built-ins without overwriting database-managed products."""
    definitions = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    renderers = _renderer_manifest()
    slugs = [item["slug"] for item in definitions]
    existing = set((await db.scalars(select(AvatarFrame.slug).where(AvatarFrame.slug.in_(slugs)))).all())
    for definition in definitions:
        renderer = renderers[definition["slug"]]
        definition.update(
            render_key=definition["slug"], render_version=renderer["version"],
            asset_hash=renderer.get("asset_hash"),
        )
        if definition["slug"] not in existing:
            db.add(AvatarFrame(**definition))
        else:
            # Backfill deployment compatibility fields without overwriting the
            # database-managed price, copy, status, rarity or ordering.
            item = await db.get(AvatarFrame, definition["slug"])
            if item:
                item.render_key, item.render_version, item.asset_hash = (
                    definition["render_key"], renderer["version"], renderer.get("asset_hash")
                )
    await db.flush()
    return len(slugs) - len(existing)


async def frame_shop(db: AsyncSession, user_id: int | None = None) -> dict:
    owned = set((await db.scalars(select(UserAvatarFrame.frame_slug).where(UserAvatarFrame.user_id == user_id))).all()) if user_id is not None else set()
    user = await db.get(User, user_id) if user_id is not None else None
    balance = await db.get(WalletBalance, user_id) if user_id is not None else None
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


async def purchase_frame(
    db: AsyncSession, user_id: int, slug: str, *,
    render_key: str | None = None, render_version: int | None = None,
    asset_hash: str | None = None,
) -> dict:
    item = await db.scalar(select(AvatarFrame).where(AvatarFrame.slug == slug).with_for_update())
    if item is None or not _is_on_sale(item, datetime.now(timezone.utc)): raise UnknownFrameError(slug)
    if render_key is not None and (
        item.render_key != render_key
        or item.render_version != render_version
        or item.asset_hash != asset_hash
    ):
        raise UnsupportedRendererError(slug)
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if await db.scalar(select(UserAvatarFrame.id).where(UserAvatarFrame.user_id == user_id, UserAvatarFrame.frame_slug == slug)):
        raise AlreadyOwnedError(slug)
    balance = await db.get(WalletBalance, user_id)
    # New accounts do not have a wallet row until their first wallet event.
    # Zero-price catalogue items must still be purchasable safely.
    if balance is None:
        balance = WalletBalance(user_id=user_id)
        db.add(balance)
        await db.flush()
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
