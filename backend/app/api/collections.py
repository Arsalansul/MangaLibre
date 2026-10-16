from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user, get_optional_user
from app.database.session import get_db
from app.models.models import Collection, CollectionItem, CollectionReport, CollectionSave, Title, User
from app.schemas.schemas import (
    CollectionCreate, CollectionItemCreate, CollectionItemUpdate, CollectionListResponse,
    CollectionReorder, CollectionReportCreate, CollectionResponse, CollectionUpdate,
)
from app.services.collection_service import (
    MAX_COLLECTIONS_PER_USER, MAX_ITEMS_PER_COLLECTION, can_view, collection_by_slug,
    collection_load, make_slug, serialize_collection, user_collection_count,
)
from app.services.content_moderation import public_title_clause

router = APIRouter()


def not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Коллекция не найдена")


async def owned_collection(db: AsyncSession, slug: str, user: User) -> Collection:
    collection = await collection_by_slug(db, slug)
    if collection is None or collection.owner_id != user.id:
        raise not_found()
    return collection


@router.get("", response_model=CollectionListResponse)
async def list_collections(
    q: str | None = Query(default=None, max_length=120), page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50), db: AsyncSession = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    filters = [Collection.visibility == "public"]
    if q and q.strip():
        term = f"%{q.strip().lower()}%"
        filters.append(or_(func.lower(Collection.name).like(term), func.lower(Collection.description).like(term)))
    total = int(await db.scalar(select(func.count(Collection.id)).where(*filters)) or 0)
    rows = (await db.execute(select(Collection).options(*collection_load()).where(*filters)
        .order_by(Collection.updated_at.desc(), Collection.id.desc()).offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [serialize_collection(row, user) for row in rows]}


@router.get("/mine", response_model=CollectionListResponse)
async def my_collections(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=50),
                         db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    where = Collection.owner_id == user.id
    total = int(await db.scalar(select(func.count(Collection.id)).where(where)) or 0)
    rows = (await db.execute(select(Collection).options(*collection_load()).where(where)
        .order_by(Collection.updated_at.desc(), Collection.id.desc()).offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [serialize_collection(row, user) for row in rows]}


@router.get("/saved", response_model=CollectionListResponse)
async def saved_collections(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=50),
                            db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    visible = or_(Collection.visibility.in_(("public", "unlisted")), Collection.owner_id == user.id)
    base = select(Collection).join(CollectionSave).where(CollectionSave.user_id == user.id, visible)
    total = int(await db.scalar(select(func.count(Collection.id)).join(CollectionSave).where(CollectionSave.user_id == user.id, visible)) or 0)
    rows = (await db.execute(base.options(*collection_load()).order_by(CollectionSave.created_at.desc())
        .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [serialize_collection(row, user) for row in rows]}


@router.get("/profile/{username}", response_model=CollectionListResponse)
async def profile_collections(username: str, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=50),
                              db: AsyncSession = Depends(get_db), user: User | None = Depends(get_optional_user)):
    owner = (await db.execute(select(User).where(func.lower(User.username) == username.lower()))).scalar_one_or_none()
    if owner is None or (not owner.profile_is_public and (user is None or user.id != owner.id)):
        raise HTTPException(status_code=404, detail="Профиль не найден")
    visibility = Collection.visibility == "public" if not user or user.id != owner.id else Collection.owner_id == owner.id
    where = (Collection.owner_id == owner.id, visibility)
    total = int(await db.scalar(select(func.count(Collection.id)).where(*where)) or 0)
    rows = (await db.execute(select(Collection).options(*collection_load()).where(*where)
        .order_by(Collection.updated_at.desc()).offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [serialize_collection(row, user) for row in rows]}


@router.get("/title/{title_id}", response_model=CollectionListResponse)
async def title_collections(
    title_id: int,
    page_size: int = Query(6, ge=1, le=12),
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(get_optional_user),
):
    """Public collections containing a title, ranked for lightweight discovery."""
    filters = (
        CollectionItem.title_id == title_id,
        Collection.visibility == "public",
    )
    total = int(await db.scalar(
        select(func.count(Collection.id)).join(CollectionItem).where(*filters)
    ) or 0)
    save_count = (
        select(func.count(CollectionSave.id))
        .where(CollectionSave.collection_id == Collection.id)
        .correlate(Collection)
        .scalar_subquery()
    )
    rows = (await db.execute(
        select(Collection)
        .join(CollectionItem)
        .options(*collection_load())
        .where(*filters)
        .order_by(save_count.desc(), Collection.updated_at.desc(), Collection.id.desc())
        .limit(page_size)
    )).scalars().all()
    return {
        "total": total,
        "page": 1,
        "page_size": page_size,
        "items": [
            serialize_collection(row, user, cover_exclude_title_id=title_id)
            for row in rows
        ],
    }


@router.post("", response_model=CollectionResponse, status_code=status.HTTP_201_CREATED)
async def create_collection(payload: CollectionCreate, db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_user)):
    if await user_collection_count(db, user.id) >= MAX_COLLECTIONS_PER_USER:
        raise HTTPException(status_code=409, detail="Достигнут лимит: 50 коллекций")
    if payload.visibility != "private":
        raise HTTPException(status_code=409, detail="Пустую коллекцию можно создать только как черновик")
    collection = Collection(owner_id=user.id, slug=make_slug(payload.name), **payload.model_dump())
    db.add(collection)
    await db.commit()
    return serialize_collection(await collection_by_slug(db, collection.slug), user, include_items=True)


@router.get("/{slug}", response_model=CollectionResponse)
async def get_collection(slug: str, db: AsyncSession = Depends(get_db), user: User | None = Depends(get_optional_user)):
    collection = await collection_by_slug(db, slug)
    if collection is None or not can_view(collection, user):
        raise not_found()
    return serialize_collection(collection, user, include_items=True)


@router.patch("/{slug}", response_model=CollectionResponse)
async def update_collection(slug: str, payload: CollectionUpdate, db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_user)):
    collection = await owned_collection(db, slug, user)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("visibility") in {"public", "unlisted"} and not collection.items:
        raise HTTPException(status_code=409, detail="Нельзя опубликовать пустую коллекцию")
    for key, value in changes.items():
        setattr(collection, key, value)
    await db.commit()
    return serialize_collection(await collection_by_slug(db, slug), user, include_items=True)


@router.delete("/{slug}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_collection(slug: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    collection = await owned_collection(db, slug, user)
    await db.delete(collection)
    await db.commit()
    return Response(status_code=204)


@router.post("/{slug}/items", response_model=CollectionResponse, status_code=status.HTTP_201_CREATED)
async def add_collection_item(slug: str, payload: CollectionItemCreate, db: AsyncSession = Depends(get_db),
                              user: User = Depends(get_current_user)):
    collection = await owned_collection(db, slug, user)
    if len(collection.items) >= MAX_ITEMS_PER_COLLECTION:
        raise HTTPException(status_code=409, detail="Достигнут лимит: 100 тайтлов")
    if not await db.scalar(select(Title.id).where(
        Title.id == payload.title_id, public_title_clause(),
    )):
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    if any(item.title_id == payload.title_id for item in collection.items):
        raise HTTPException(status_code=409, detail="Тайтл уже находится в коллекции")
    db.add(CollectionItem(collection_id=collection.id, title_id=payload.title_id,
                          position=len(collection.items), note=payload.note.strip()))
    collection.updated_at = func.now()
    await db.commit()
    return serialize_collection(await collection_by_slug(db, slug), user, include_items=True)


@router.patch("/{slug}/items/{title_id}", response_model=CollectionResponse)
async def update_collection_item(slug: str, title_id: int, payload: CollectionItemUpdate,
                                 db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    collection = await owned_collection(db, slug, user)
    item = next((item for item in collection.items if item.title_id == title_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден в коллекции")
    item.note = payload.note.strip()
    collection.updated_at = func.now()
    await db.commit()
    return serialize_collection(await collection_by_slug(db, slug), user, include_items=True)


@router.delete("/{slug}/items/{title_id}", response_model=CollectionResponse)
async def remove_collection_item(slug: str, title_id: int, db: AsyncSession = Depends(get_db),
                                 user: User = Depends(get_current_user)):
    collection = await owned_collection(db, slug, user)
    item = next((item for item in collection.items if item.title_id == title_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден в коллекции")
    remaining = [entry for entry in collection.items if entry.id != item.id]
    for offset, entry in enumerate(remaining, 1):
        entry.position = -offset
    await db.flush()
    await db.delete(item)
    await db.flush()
    for position, entry in enumerate(remaining):
        entry.position = position
    collection.updated_at = func.now()
    await db.commit()
    # The request-scoped session may still hold the pre-delete relationship in
    # its identity map. Expire it before serialising the fresh collection so
    # the response cannot include the item that was just removed.
    db.expire_all()
    return serialize_collection(await collection_by_slug(db, slug), user, include_items=True)


@router.put("/{slug}/reorder", response_model=CollectionResponse)
async def reorder_collection(slug: str, payload: CollectionReorder, db: AsyncSession = Depends(get_db),
                             user: User = Depends(get_current_user)):
    collection = await owned_collection(db, slug, user)
    current = {item.title_id: item for item in collection.items}
    if len(payload.title_ids) != len(set(payload.title_ids)) or set(payload.title_ids) != set(current):
        raise HTTPException(status_code=422, detail="Порядок должен содержать все тайтлы коллекции ровно один раз")
    for offset, item in enumerate(current.values(), 1):
        item.position = -offset
    await db.flush()
    for position, title_id in enumerate(payload.title_ids):
        current[title_id].position = position
    collection.updated_at = func.now()
    await db.commit()
    return serialize_collection(await collection_by_slug(db, slug), user, include_items=True)


@router.post("/{slug}/save", status_code=status.HTTP_204_NO_CONTENT)
async def save_collection(slug: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    collection = await collection_by_slug(db, slug)
    if collection is None or not can_view(collection, user):
        raise not_found()
    if collection.owner_id == user.id:
        raise HTTPException(status_code=409, detail="Свою коллекцию сохранять не нужно")
    db.add(CollectionSave(collection_id=collection.id, user_id=user.id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
    return Response(status_code=204)


@router.delete("/{slug}/save", status_code=status.HTTP_204_NO_CONTENT)
async def unsave_collection(slug: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    collection = await collection_by_slug(db, slug)
    if collection is None or not can_view(collection, user):
        raise not_found()
    saved = (await db.execute(select(CollectionSave).where(CollectionSave.collection_id == collection.id,
                                                           CollectionSave.user_id == user.id))).scalar_one_or_none()
    if saved:
        await db.delete(saved)
        await db.commit()
    return Response(status_code=204)


@router.post("/{slug}/report", status_code=status.HTTP_201_CREATED)
async def report_collection(slug: str, payload: CollectionReportCreate, db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_user)):
    collection = await collection_by_slug(db, slug)
    if collection is None or not can_view(collection, user):
        raise not_found()
    if collection.owner_id == user.id:
        raise HTTPException(status_code=409, detail="Нельзя пожаловаться на свою коллекцию")
    db.add(CollectionReport(collection_id=collection.id, reporter_id=user.id,
                            reason=payload.reason, details=payload.details.strip()))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Жалоба уже отправлена")
    return {"status": "reported"}
