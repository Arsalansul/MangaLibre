"""Behavioural contract for reader-created collections.

The route functions are exercised against the real SQLAlchemy schema.  This
keeps the tests small while still covering uniqueness, cascades and visibility
rules that are easy to accidentally lose when the HTTP layer is refactored.
"""

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import collections as api
from app.main import app
from app.services import collection_service
from app.models.models import (
    Base,
    Collection,
    CollectionItem,
    CollectionReport,
    CollectionSave,
    Title,
    User,
)
from app.schemas.schemas import (
    CollectionCreate,
    CollectionItemCreate,
    CollectionItemUpdate,
    CollectionReorder,
    CollectionReportCreate,
    CollectionUpdate,
)


async def make_db():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    db = factory()
    owner = User(
        username="owner",
        email="owner@example.com",
        hashed_password="unused",
        profile_is_public=True,
    )
    reader = User(
        username="reader",
        email="reader@example.com",
        hashed_password="unused",
        profile_is_public=True,
    )
    private_reader = User(
        username="hidden",
        email="hidden@example.com",
        hashed_password="unused",
        profile_is_public=False,
    )
    titles = [
        Title(
            mangadex_id=f"collection-title-{index}",
            title=f"Title {index}",
            cover_image=f"/covers/{index}.jpg",
            type="manga",
            year=2020 + index,
        )
        for index in range(3)
    ]
    db.add_all([owner, reader, private_reader, *titles])
    await db.commit()
    return engine, db, owner, reader, private_reader, titles


async def draft(db, owner, name="Curated shelf"):
    result = await api.create_collection(
        CollectionCreate(name=name, description="A deliberate selection", visibility="private"),
        db,
        owner,
    )
    expire_collection_state(db)
    return result


async def add(db, owner, slug, title, note=""):
    result = await api.add_collection_item(
        slug,
        CollectionItemCreate(title_id=title.id, note=note),
        db,
        owner,
    )
    expire_collection_state(db)
    return result


def expire_collection_state(db):
    """Model the fresh session FastAPI gives the next HTTP request."""
    for instance in list(db.identity_map.values()):
        if isinstance(instance, (Collection, CollectionItem, CollectionSave)):
            db.expire(instance)


@pytest.mark.asyncio
async def test_collection_mutations_require_authentication() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        requests = (
            ("POST", "/api/collections", {"name": "Draft"}),
            ("PATCH", "/api/collections/missing", {"name": "Changed"}),
            ("DELETE", "/api/collections/missing", None),
            ("POST", "/api/collections/missing/items", {"title_id": 1}),
            ("PUT", "/api/collections/missing/reorder", {"title_ids": [1]}),
            ("POST", "/api/collections/missing/save", None),
            ("POST", "/api/collections/missing/report", {"reason": "spam"}),
        )
        for method, path, body in requests:
            response = await client.request(method, path, json=body)
            assert response.status_code == 401, (method, path, response.text)


@pytest.mark.asyncio
async def test_draft_crud_publish_rules_and_owner_only_mutation() -> None:
    engine, db, owner, reader, _hidden, titles = await make_db()
    try:
        with pytest.raises(HTTPException) as public_empty:
            await api.create_collection(
                CollectionCreate(name="Too soon", visibility="public"), db, owner
            )
        assert public_empty.value.status_code == 409

        created = await draft(db, owner, "  The essentials  ")
        assert created["name"] == "The essentials"
        assert created["visibility"] == "private"
        assert created["is_owner"] is True
        assert created["items"] == []

        with pytest.raises(HTTPException) as publish_empty:
            await api.update_collection(
                created["slug"], CollectionUpdate(visibility="public"), db, owner
            )
        assert publish_empty.value.status_code == 409

        await add(db, owner, created["slug"], titles[0], "  start here  ")
        published = await api.update_collection(
            created["slug"],
            CollectionUpdate(name="Essentials", visibility="public"),
            db,
            owner,
        )
        assert published["name"] == "Essentials"
        assert published["items"][0]["note"] == "start here"

        with pytest.raises(HTTPException) as not_owner:
            await api.update_collection(
                created["slug"], CollectionUpdate(name="Hijacked"), db, reader
            )
        assert not_owner.value.status_code == 404

        response = await api.delete_collection(created["slug"], db, owner)
        assert response.status_code == 204
        assert await db.scalar(select(func.count(Collection.id))) == 0
        assert await db.scalar(select(func.count(CollectionItem.id))) == 0
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_visibility_catalog_search_and_profile_are_safe() -> None:
    engine, db, owner, reader, hidden, titles = await make_db()
    try:
        public = await draft(db, owner, "Public robots")
        await add(db, owner, public["slug"], titles[0])
        await api.update_collection(public["slug"], CollectionUpdate(visibility="public"), db, owner)

        unlisted = await draft(db, owner, "Secret robots")
        await add(db, owner, unlisted["slug"], titles[1])
        await api.update_collection(unlisted["slug"], CollectionUpdate(visibility="unlisted"), db, owner)
        private = await draft(db, owner, "Private robots")

        listing = await api.list_collections("robots", 1, 20, db, reader)
        assert listing["total"] == 1
        assert [item["slug"] for item in listing["items"]] == [public["slug"]]
        assert listing["items"][0]["items"] == []

        assert (await api.get_collection(unlisted["slug"], db, reader))["slug"] == unlisted["slug"]
        for slug in (private["slug"], "does-not-exist"):
            with pytest.raises(HTTPException) as unavailable:
                await api.get_collection(slug, db, reader)
            assert (unavailable.value.status_code, unavailable.value.detail) == (
                404,
                "Коллекция не найдена",
            )

        profile = await api.profile_collections("OWNER", 1, 20, db, reader)
        assert profile["total"] == 1
        assert profile["items"][0]["slug"] == public["slug"]

        hidden_collection = await draft(db, hidden, "Hidden owner")
        await add(db, hidden, hidden_collection["slug"], titles[2])
        await api.update_collection(
            hidden_collection["slug"], CollectionUpdate(visibility="public"), db, hidden
        )
        with pytest.raises(HTTPException) as private_profile:
            await api.profile_collections("hidden", 1, 20, db, reader)
        assert private_profile.value.status_code == 404
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_collection_covers_use_the_public_cover_url(monkeypatch) -> None:
    engine, db, owner, reader, _hidden, titles = await make_db()
    try:
        titles[0].cover_image = "https://uploads.mangadex.org/covers/manga/cover.jpg"
        await db.commit()
        monkeypatch.setattr(
            collection_service,
            "public_cover_url",
            lambda stored: f"https://mangalibre.test/api/covers/proxy/{stored.rsplit('/', 1)[-1]}",
        )

        collection = await draft(db, owner, "Proxied covers")
        await add(db, owner, collection["slug"], titles[0])
        await api.update_collection(
            collection["slug"], CollectionUpdate(visibility="public"), db, owner
        )
        expire_collection_state(db)
        detail = await api.get_collection(collection["slug"], db, reader)
        listing = await api.list_collections(None, 1, 20, db, reader)

        expected = "https://mangalibre.test/api/covers/proxy/cover.jpg"
        assert listing["items"][0]["covers"] == [expected]
        assert detail["items"][0]["title"]["cover_image"] == expected
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_collection_items_include_localized_titles() -> None:
    engine, db, owner, reader, _hidden, titles = await make_db()
    try:
        titles[0].localized_titles = {"ru": "Русское название", "en": "English title"}
        await db.commit()

        collection = await draft(db, owner, "Localized titles")
        await add(db, owner, collection["slug"], titles[0])
        await api.update_collection(
            collection["slug"], CollectionUpdate(visibility="public"), db, owner
        )
        expire_collection_state(db)

        detail = await api.get_collection(collection["slug"], db, reader)

        assert detail["items"][0]["title"]["localized_titles"] == {
            "ru": "Русское название",
            "en": "English title",
        }
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_title_collections_are_public_ranked_and_exclude_current_cover() -> None:
    engine, db, owner, reader, hidden, titles = await make_db()
    try:
        popular = await draft(db, owner, "Popular shelf")
        await add(db, owner, popular["slug"], titles[0])
        await add(db, owner, popular["slug"], titles[1])
        await api.update_collection(
            popular["slug"], CollectionUpdate(visibility="public"), db, owner
        )
        await api.save_collection(popular["slug"], db, reader)
        await api.save_collection(popular["slug"], db, hidden)

        recent = await draft(db, owner, "Recent shelf")
        await add(db, owner, recent["slug"], titles[0])
        await add(db, owner, recent["slug"], titles[2])
        await api.update_collection(
            recent["slug"], CollectionUpdate(visibility="public"), db, owner
        )

        secret = await draft(db, owner, "Secret shelf")
        await add(db, owner, secret["slug"], titles[0])
        await api.update_collection(
            secret["slug"], CollectionUpdate(visibility="unlisted"), db, owner
        )
        expire_collection_state(db)

        result = await api.title_collections(titles[0].id, 6, db, reader)

        assert result["total"] == 2
        assert [item["slug"] for item in result["items"]] == [
            popular["slug"],
            recent["slug"],
        ]
        assert result["items"][0]["covers"] == [
            collection_service.public_cover_url(titles[1].cover_image)
        ]
        assert result["items"][1]["covers"] == [
            collection_service.public_cover_url(titles[2].cover_image)
        ]
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_items_are_unique_editable_removable_and_reorder_requires_exact_set() -> None:
    engine, db, owner, _reader, _hidden, titles = await make_db()
    try:
        collection = await draft(db, owner)
        for title in titles:
            await add(db, owner, collection["slug"], title)

        with pytest.raises(HTTPException) as duplicate:
            await add(db, owner, collection["slug"], titles[0])
        assert duplicate.value.status_code == 409
        with pytest.raises(HTTPException) as missing_title:
            await api.add_collection_item(
                collection["slug"], CollectionItemCreate(title_id=999_999), db, owner
            )
        assert missing_title.value.status_code == 404

        reordered = await api.reorder_collection(
            collection["slug"],
            CollectionReorder(title_ids=[titles[2].id, titles[0].id, titles[1].id]),
            db,
            owner,
        )
        assert [item["title"]["id"] for item in reordered["items"]] == [
            titles[2].id,
            titles[0].id,
            titles[1].id,
        ]
        assert [item["position"] for item in reordered["items"]] == [0, 1, 2]

        for invalid in ([titles[0].id], [titles[0].id] * 3):
            with pytest.raises(HTTPException) as bad_order:
                await api.reorder_collection(
                    collection["slug"], CollectionReorder(title_ids=invalid), db, owner
                )
            assert bad_order.value.status_code == 422

        edited = await api.update_collection_item(
            collection["slug"],
            titles[0].id,
            CollectionItemUpdate(note="  a useful note  "),
            db,
            owner,
        )
        assert next(
            item for item in edited["items"] if item["title"]["id"] == titles[0].id
        )["note"] == "a useful note"

        removed = await api.remove_collection_item(collection["slug"], titles[0].id, db, owner)
        assert [item["position"] for item in removed["items"]] == [0, 1]
        assert {item["title"]["id"] for item in removed["items"]} == {
            titles[1].id,
            titles[2].id,
        }
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_save_is_idempotent_live_and_hidden_when_collection_becomes_private() -> None:
    engine, db, owner, reader, _hidden, titles = await make_db()
    try:
        collection = await draft(db, owner)
        await add(db, owner, collection["slug"], titles[0])
        await api.update_collection(
            collection["slug"], CollectionUpdate(visibility="public"), db, owner
        )

        with pytest.raises(HTTPException) as own_save:
            await api.save_collection(collection["slug"], db, owner)
        assert own_save.value.status_code == 409

        assert (await api.save_collection(collection["slug"], db, reader)).status_code == 204
        assert (await api.save_collection(collection["slug"], db, reader)).status_code == 204
        # The idempotency path deliberately rolls back a uniqueness race.  A
        # new HTTP request gets a new dependency session; refresh the direct-
        # call test's user to model that boundary.
        await db.refresh(reader)
        assert await db.scalar(select(func.count(CollectionSave.id))) == 1
        saved = await api.saved_collections(1, 50, db, reader)
        assert saved["total"] == 1
        assert saved["items"][0]["is_saved"] is True

        await api.update_collection(
            collection["slug"], CollectionUpdate(name="Changed live"), db, owner
        )
        assert (await api.saved_collections(1, 50, db, reader))["items"][0]["name"] == "Changed live"

        await api.update_collection(
            collection["slug"], CollectionUpdate(visibility="private"), db, owner
        )
        assert (await api.saved_collections(1, 50, db, reader))["total"] == 0
        with pytest.raises(HTTPException) as hidden:
            await api.unsave_collection(collection["slug"], db, reader)
        assert hidden.value.status_code == 404
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_reports_are_single_per_reader_and_forbid_self_report() -> None:
    engine, db, owner, reader, _hidden, titles = await make_db()
    try:
        collection = await draft(db, owner)
        await add(db, owner, collection["slug"], titles[0])
        await api.update_collection(
            collection["slug"], CollectionUpdate(visibility="public"), db, owner
        )
        payload = CollectionReportCreate(reason="spoilers", details="  finale in title  ")

        with pytest.raises(HTTPException) as self_report:
            await api.report_collection(collection["slug"], payload, db, owner)
        assert self_report.value.status_code == 409

        assert await api.report_collection(collection["slug"], payload, db, reader) == {
            "status": "reported"
        }
        report = (await db.execute(select(CollectionReport))).scalar_one()
        assert report.reason == "spoilers"
        assert report.details == "finale in title"
        with pytest.raises(HTTPException) as duplicate:
            await api.report_collection(collection["slug"], payload, db, reader)
        assert duplicate.value.status_code == 409
    finally:
        await db.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_collection_and_item_limits(monkeypatch) -> None:
    engine, db, owner, _reader, _hidden, titles = await make_db()
    try:
        monkeypatch.setattr(api, "MAX_COLLECTIONS_PER_USER", 1)
        collection = await draft(db, owner, "Only one")
        with pytest.raises(HTTPException) as collection_limit:
            await draft(db, owner, "One too many")
        assert collection_limit.value.status_code == 409

        monkeypatch.setattr(api, "MAX_ITEMS_PER_COLLECTION", 1)
        await add(db, owner, collection["slug"], titles[0])
        with pytest.raises(HTTPException) as item_limit:
            await add(db, owner, collection["slug"], titles[1])
        assert item_limit.value.status_code == 409
    finally:
        await db.close()
        await engine.dispose()
