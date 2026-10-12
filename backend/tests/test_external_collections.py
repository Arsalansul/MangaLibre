import httpx
import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Base, Collection, CollectionItem, SourceTitleMapping, Title, TitleNameKey, User,
)
from app.services import external_collections
from app.services.external_collections import (
    import_mangabuff_collection, import_mangabuff_collections,
    import_mangadex_list, import_remanga_collections,
)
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


@pytest.mark.asyncio
async def test_mangabuff_import_logs_in_matches_sources_and_falls_back_to_name(monkeypatch):
    engine, db, titles = await make_db()
    db.add(SourceTitleMapping(
        title_id=titles[1].id,
        source_key="mwx-mangabuff",
        source_title_id="https://mangabuff.ru/manga/doktor-stoun",
    ))
    await db.commit()
    monkeypatch.setattr(
        external_collections,
        "get_settings",
        lambda: SimpleNamespace(MANGABUFF_LOGIN="reader@example.test", MANGABUFF_PASSWORD="secret"),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login" and request.method == "GET":
            return httpx.Response(200, text='<meta name="csrf-token" content="csrf-test">')
        if request.url.path == "/login" and request.method == "POST":
            return httpx.Response(200, json={"status": True})
        assert request.url.path == "/collections/3242"
        return httpx.Response(200, text="""
            <html><head><meta name="description" content="Стартовая подборка"></head><body>
            <h1>Наука и приключения</h1>
            <a href="/manga/doktor-stoun"><span>Другое отображаемое имя</span></a>
            <a href="https://mangabuff.ru/manga/bashnya-boga">Башня Бога</a>
            <a href="/manga/top">Популярное</a>
            </body></html>
        """)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    try:
        result = await import_mangabuff_collection(
            db, "https://mangabuff.ru/collections/3242", client=client
        )
    finally:
        await client.aclose()

    assert result.imported == 2
    assert result.missing == 0
    collection = (await db.execute(select(Collection))).scalar_one()
    assert collection.source_key == "mangabuff"
    assert collection.source_collection_id == "3242"
    assert collection.name == "Наука и приключения"
    assert collection.description == "Стартовая подборка"
    rows = (await db.execute(select(CollectionItem).order_by(CollectionItem.position))).scalars().all()
    assert [row.title_id for row in rows] == [titles[1].id, titles[0].id]
    await db.close()
    await engine.dispose()


def test_mangabuff_import_rejects_untrusted_urls():
    with pytest.raises(ValueError, match="MangaBuff collection URL"):
        external_collections.mangabuff_collection_id(
            "https://mangabuff.ru.evil.example/collections/3242"
        )


@pytest.mark.asyncio
async def test_mangabuff_get_waits_and_retries_after_rate_limit(monkeypatch):
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, text="ok")

    sleep = AsyncMock()
    monkeypatch.setattr(external_collections.asyncio, "sleep", sleep)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        response = await external_collections._mangabuff_get(
            client, "https://mangabuff.ru/collections?page=2", request_interval=1.5,
        )

    assert response.text == "ok"
    assert attempts == 2
    assert [call.args[0] for call in sleep.await_args_list] == [1.5, 60.0, 1.5]


@pytest.mark.asyncio
async def test_mangabuff_bulk_import_logs_in_once_and_walks_all_pages(monkeypatch):
    engine, db, _titles = await make_db()
    monkeypatch.setattr(
        external_collections,
        "get_settings",
        lambda: SimpleNamespace(MANGABUFF_LOGIN="reader@example.test", MANGABUFF_PASSWORD="secret"),
    )
    requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, str(request.url)))
        if request.url.path == "/login" and request.method == "GET":
            return httpx.Response(200, text='<meta name="csrf-token" content="csrf-test">')
        if request.url.path == "/login" and request.method == "POST":
            return httpx.Response(200, json={"status": True})
        if request.url.path == "/collections":
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(200, text='''
                    <a href="/collections/10">Первая</a>
                    <a href="https://mangabuff.ru/collections/11">Вторая</a>
                    <a href="/collections?page=2">2</a>
                ''')
            assert page == "2"
            return httpx.Response(200, text='''
                <a href="/collections/11">Дубликат со страницы 1</a>
                <a href="/collections/12">Третья</a>
            ''')
        collection_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, text=f'''
            <html><head><meta name="description" content="Подборка {collection_id}"></head>
            <body><h1>Коллекция {collection_id}</h1>
            <a href="/manga/bashnya-boga">Башня Бога</a></body></html>
        ''')

    progress: list[tuple[int, int, str]] = []

    async def record(page: int, pages: int, result):
        progress.append((page, pages, result.source_collection_id))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    try:
        results = await import_mangabuff_collections(
            db, client=client, progress=record, request_interval=0,
        )
    finally:
        await client.aclose()

    assert [result.source_collection_id for result in results] == ["10", "11", "12"]
    assert progress == [(1, 2, "10"), (1, 2, "11"), (2, 2, "12")]
    assert sum(path.endswith("/login") for _method, path in requests) == 2
    assert await db.scalar(select(func.count(Collection.id))) == 3
    await db.close()
    await engine.dispose()
