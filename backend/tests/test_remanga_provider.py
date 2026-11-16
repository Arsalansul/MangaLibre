import json

import httpx
import pytest

from app.services.chapter_providers import remanga
from app.services.chapter_providers.remanga import ReMangaChapterProvider


def response(request: httpx.Request, payload: dict) -> httpx.Response:
    return httpx.Response(200, request=request, content=json.dumps(payload).encode())


@pytest.mark.asyncio
async def test_search_and_metadata_use_canonical_public_url():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/search/":
            return response(request, {"results": [{
                "dir": "example-title",
                "main_name": "Русское имя",
                "secondary_name": "English Name",
                "cover": {"high": "/media/titles/example/high.webp"},
            }]})
        assert request.url.path == "/api/v2/titles/example-title/"
        return response(request, {
            "dir": "example-title",
            "main_name": "Русское имя",
            "secondary_name": "English Name",
            "another_name": "Другой вариант",
            "description": "<p>Описание</p>",
            "cover": {"high": "titles/example/high.webp"},
            "status": {"name": "Продолжается"},
            "type": {"name": "Манхва"},
            "issue_year": 2024,
            "age_limit": {"id": 18, "name": "18+"},
            "genres": [{"name": "Фэнтези"}],
            "creators": [
                {"name": "Издатель", "type": 3},
                {"name": "Автор", "type": 1},
            ],
            "count_chapters": 12,
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.remanga.org/api/v2"
    )
    provider = ReMangaChapterProvider(client)
    try:
        found = await provider.search_titles("имя")
        assert found[0].source_id == "https://remanga.org/manga/example-title"
        metadata = await provider.catalog_metadata(found[0].source_id)
    finally:
        await client.aclose()
        await provider.close()

    assert metadata.source_title_id == "https://remanga.org/manga/example-title"
    assert metadata.snapshot["localized_titles"] == {
        "ru": "Русское имя", "en": "English Name",
    }
    assert metadata.snapshot["description"] == "Описание"
    assert metadata.snapshot["type"] == "manhwa"
    assert metadata.snapshot["year"] == 2024
    assert metadata.snapshot["chapter_count_hint"] == 12
    assert metadata.snapshot["authors"] == ["Автор"]
    assert metadata.snapshot["content_rating"] == "mature"
    assert metadata.snapshot["is_adult"] is False


@pytest.mark.asyncio
async def test_chapters_choose_largest_branch_and_skip_locked_rows():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/titles/example-title/":
            return response(request, {
                "dir": "example-title", "main_name": "Название",
                "branches": [
                    {"id": 1, "count_chapters": 2, "total_votes": 100},
                    {"id": 2, "count_chapters": 3, "total_votes": 10,
                     "publishers": [{"name": "Команда"}]},
                ],
            })
        assert request.url.path == "/api/v2/titles/chapters/"
        assert request.url.params["branch_id"] == "2"
        return response(request, {"results": [
            {"id": 12, "chapter": "2.5", "tome": 1, "name": "Экстра",
             "is_paid": False, "upload_date": "2026-01-01T00:00:00Z"},
            {"id": 11, "chapter": "2", "tome": 1, "name": "",
             "is_paid": True, "is_bought": False},
            {"id": 10, "chapter": "1", "tome": 1, "name": "Начало",
             "is_paid": False},
        ]})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.remanga.org/api/v2"
    )
    provider = ReMangaChapterProvider(client)
    try:
        chapters = await provider.get_chapters(
            "https://remanga.org/manga/example-title",
            languages=frozenset({"ru"}), limit=100,
        )
    finally:
        await client.aclose()
        await provider.close()

    assert chapters.total == 2
    assert [chapter.chapter_number for chapter in chapters.items] == ["2.5", "1"]
    assert {chapter.translator for chapter in chapters.items} == {"Команда"}
    assert chapters.items[0].source_id.endswith("/chapter/12")


@pytest.mark.asyncio
async def test_chapters_follow_v2_fifty_row_pages():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/titles/example-title/":
            return response(request, {
                "dir": "example-title", "main_name": "Название",
                "branches": [{"id": 2, "count_chapters": 51}],
            })
        assert request.url.path == "/api/v2/titles/chapters/"
        page = int(request.url.params["page"])
        start = 1 if page == 1 else 51
        stop = 51 if page == 1 else 52
        return response(request, {"results": [
            {"id": chapter_id, "chapter": str(chapter_id), "is_paid": False}
            for chapter_id in range(start, stop)
        ]})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.remanga.org/api/v2"
    )
    provider = ReMangaChapterProvider(client)
    try:
        chapters = await provider.get_chapters(
            "https://remanga.org/manga/example-title",
            languages=frozenset({"ru"}), limit=100,
        )
    finally:
        await client.aclose()
        await provider.close()

    assert chapters.total == 51
    assert len(chapters.items) == 51


@pytest.mark.asyncio
@pytest.mark.parametrize("image_host", ["img.reimg.org", "img.reimg2.org", "img3.reimg2.org"])
async def test_pages_are_flattened_and_signed_for_mwx_proxy(image_host):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/titles/chapters/12/"
        return response(request, {"pages": [
            {"link": f"https://{image_host}/1.webp"},
            {"link": f"https://{image_host}/2.webp"},
        ]})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.remanga.org/api/v2"
    )
    provider = ReMangaChapterProvider(client)
    try:
        pages = await provider.get_pages(
            "https://remanga.org/manga/example-title/chapter/12"
        )
    finally:
        await client.aclose()
        await provider.close()

    assert len(pages.pages) == 2
    assert all("/api/mwx/images/" in page for page in pages.pages)


@pytest.mark.asyncio
async def test_latest_releases_supply_work_and_chapter_identity():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/titles/last-chapters/"
        return response(request, {"results": [{
            "id": 99, "chapter": "7", "tome": 2,
            "title": {
                "dir": "new-work", "main_name": "Новинка",
                "cover": {"high": "/media/titles/new/high.webp"},
            },
        }]})

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.remanga.org/api/v2"
    )
    provider = ReMangaChapterProvider(client)
    try:
        entries = await provider.latest_releases()
    finally:
        await client.aclose()
        await provider.close()

    assert entries[0].candidate.source_id == "https://remanga.org/manga/new-work"
    assert entries[0].chapters[0].source_id.endswith("/chapter/99")
    assert entries[0].chapters[0].chapter_number == "7"


@pytest.mark.asyncio
async def test_catalog_continues_past_api_page_limit_in_reverse(monkeypatch):
    monkeypatch.setattr(remanga, "CATALOG_REQUEST_DELAY_SECONDS", 0)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v2/search/catalog/"
        assert request.url.params["page"] == "819"
        assert request.url.params["ordering"] == "-id"
        return response(request, {
            "results": [{"dir": "later-title", "main_name": "Поздний тайтл"}],
            "meta": {"total_pages": 1819, "page": 819},
        })

    client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.remanga.org/api/v2"
    )
    provider = ReMangaChapterProvider(client)
    provider._catalog_total_pages = 1819
    try:
        rows = await provider.get_catalog(max_pages=1, start_page=1001)
    finally:
        await client.aclose()
        await provider.close()

    assert rows == [{
        "link": "https://remanga.org/manga/later-title",
        "title": "Поздний тайтл",
        "cover": "",
    }]
