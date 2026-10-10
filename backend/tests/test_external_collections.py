import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, Collection, CollectionItem, Title, TitleNameKey, User
from app.services.external_collections import import_mangadex_list, import_remanga_collections
from app.services.title_match import normalized_name


async def make_db():
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    db = async_sessionmaker(engine, expire_on_commit=False)()
    titles = [
        Title(mangadex_id="11111111-1111-1111-1111-111111111111", title="Башня Бога", year=2010),
        Title(mangadex_id="22222222-2222-2222-2222-222222222222", title="Доктор Стоун", year=2017),
    ]
    db.add_all(titles)
    await db.flush()
    db.add_all([
        TitleNameKey(title_id=title.id, name_key=normalized_name(title.title)) for title in titles
    ])
    await db.commit()
    return engine, db, titles


@pytest.mark.asyncio
async def test_remanga_import_is_public_owned_and_idempotent():
    engine, db, titles = await make_db()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/titles/collections/":
            return httpx.Response(200, json={
                "next": None, "results": [{"id": 47, "name": "Для новичков", "is_published": True}],
            })
        assert request.url.path == "/api/v2/titles/collections/47/"
        return httpx.Response(200, json={
                "id": 47,
                "name": "Для новичков",
                "description": "Стартовая подборка",
                "is_published": True,
                "titles": [
                    {"id": 1, "main_name": "Башня Бога", "secondary_name": "Tower of God", "another_name": "", "issue_year": 2010},
                    {"id": 2, "main_name": "Нет в каталоге", "secondary_name": "Missing", "another_name": "", "issue_year": 2024},
                ],
        })

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.remanga.org")
    try:
        first = await import_remanga_collections(db, client=client)
        second = await import_remanga_collections(db, client=client)
    finally:
        await client.aclose()

    assert first[0].imported == 1
    assert first[0].missing == 1
    assert second[0].collection_id == first[0].collection_id
    collection = (await db.execute(select(Collection))).scalar_one()
    owner = (await db.execute(select(User).where(User.id == collection.owner_id))).scalar_one()
    assert owner.username == "MangaLibre"
    assert collection.visibility == "public"
    assert collection.source_key == "remanga"
    assert await db.scalar(select(func.count(CollectionItem.id))) == 1
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_mangadex_import_accepts_only_public_lists_and_keeps_order():
    engine, db, titles = await make_db()
    list_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/list/{list_id}"
        return httpx.Response(200, json={"data": {
            "attributes": {"name": "Public picks", "visibility": "public"},
            "relationships": [
                {"id": titles[1].mangadex_id, "type": "manga"},
                {"id": "missing-manga", "type": "manga"},
                {"id": titles[0].mangadex_id, "type": "manga"},
                {"id": "owner-id", "type": "user"},
            ],
        }})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.mangadex.org")
    try:
        result = await import_mangadex_list(db, f"https://mangadex.org/list/{list_id}/public-picks", client=client)
    finally:
        await client.aclose()
    assert result.imported == 2
    assert result.missing == 1
    rows = (await db.execute(select(CollectionItem).order_by(CollectionItem.position))).scalars().all()
    assert [row.title_id for row in rows] == [titles[1].id, titles[0].id]
    await db.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_mangadex_private_list_is_rejected():
    engine, db, _ = await make_db()
    list_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"data": {
            "attributes": {"name": "Private", "visibility": "private"}, "relationships": [],
        }})),
        base_url="https://api.mangadex.org",
    )
    try:
        with pytest.raises(ValueError, match="not public"):
            await import_mangadex_list(db, list_id, client=client)
    finally:
        await client.aclose()
        await db.close()
        await engine.dispose()
