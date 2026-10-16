import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.models import Collection, CollectionItem, CollectionSave, User
from app.services.cover_urls import public_cover_url
from app.services.content_moderation import is_title_public

MAX_COLLECTIONS_PER_USER = 50
MAX_ITEMS_PER_COLLECTION = 100


def make_slug(name: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64] or "collection"
    return f"{stem}-{uuid.uuid4().hex[:10]}"


def collection_load():
    return (
        selectinload(Collection.owner),
        selectinload(Collection.items).selectinload(CollectionItem.title),
        selectinload(Collection.saves),
    )


async def collection_by_slug(db: AsyncSession, slug: str) -> Collection | None:
    return (await db.execute(
        select(Collection).options(*collection_load()).where(Collection.slug == slug)
    )).scalar_one_or_none()


def can_view(collection: Collection, user: User | None) -> bool:
    return bool(
        (user and collection.owner_id == user.id)
        or collection.visibility in {"public", "unlisted"}
    )


def serialize_collection(
    collection: Collection,
    user: User | None,
    *,
    include_items: bool = False,
    cover_exclude_title_id: int | None = None,
) -> dict:
    items = [
        item for item in sorted(collection.items, key=lambda item: item.position)
        if is_title_public(item.title)
    ]
    return {
        "id": collection.id,
        "slug": collection.slug,
        "name": collection.name,
        "description": collection.description or "",
        "visibility": collection.visibility,
        "source_key": collection.source_key,
        "source_url": collection.source_url,
        "synced_at": collection.synced_at,
        "owner": {"username": collection.owner.username, "avatar": collection.owner.avatar},
        "item_count": len(items),
        "save_count": len(collection.saves),
        "is_saved": bool(user and any(save.user_id == user.id for save in collection.saves)),
        "is_owner": bool(user and collection.owner_id == user.id),
        "covers": [
            public_cover_url(item.title.cover_image)
            for item in items
            if item.title.cover_image and item.title_id != cover_exclude_title_id
        ][:4],
        "created_at": collection.created_at,
        "updated_at": collection.updated_at,
        "items": [{
            "title": {
                "id": item.title.id,
                "title": item.title.title,
                "localized_titles": item.title.localized_titles or {},
                "cover_image": public_cover_url(item.title.cover_image),
                "type": item.title.type,
                "year": item.title.year,
            },
            "position": item.position,
            "note": item.note or "",
        } for item in items] if include_items else [],
    }


async def user_collection_count(db: AsyncSession, user_id: int) -> int:
    return int(await db.scalar(select(func.count(Collection.id)).where(Collection.owner_id == user_id)) or 0)
