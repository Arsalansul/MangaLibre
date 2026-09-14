import asyncio
import threading
import time

import httpx
import pytest
from fastapi import FastAPI
from jose import jwt

from app.api import mwx as api
from app.core.config import get_settings
from app.scripts.import_mangabuff_title import matching_titles
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.base import SourceLimits
from app.services.chapter_providers.mangabuff import MwxMangabuffProvider, image_token, validate_url


@pytest.mark.parametrize("url", [
    "http://mangabuff.ru/a", "https://mangabuff.ru.evil.test/a", "https://127.0.0.1/a",
    "https://evil.test/a", "https://mangabuff.ru:8443/a", "https://x@mangabuff.ru/a",
    "https://c3.mangabuff.ru.evil.test/a", "https://mangabuff.ru/a#fragment",
])
def test_rejects_external_or_ambiguous_urls(url):
    with pytest.raises(ValueError):
        validate_url(url, image=True)


def test_registered_and_numbered_by_url():
    provider = chapter_provider_registry.get("mwx-mangabuff")
    chapters = provider.chapters_from_metadata({"chapters": [
        {"link": "https://mangabuff.ru/manga/test/1/95", "title": "Том 1\n Глава 95"},
        {"link": "https://mangabuff.ru/manga/test/1/1.50", "title": "Глава 1.5"},
    ]})
    assert [c.chapter_number for c in chapters] == ["95", "1.5"]
    assert chapters[0].title == "Том 1 Глава 95"
    assert chapters[0].external_url is None


@pytest.mark.asyncio
async def test_wrong_language_does_not_fetch(monkeypatch):
    provider = MwxMangabuffProvider()
    async def unexpected(*args):
        pytest.fail("Unexpected source request")
    monkeypatch.setattr(provider, "get_metadata", unexpected)
    assert (await provider.get_chapters("unused", languages=frozenset({"en"}))).items == ()


@pytest.mark.asyncio
async def test_pages_are_signed_proxy_urls(monkeypatch):
    from app.services.chapter_providers import mangabuff
    class Engine:
        def chapter(self, url):
            return ["https://c3.mangabuff.ru/chapters/test/1.jpeg"]
    monkeypatch.setattr(mangabuff, "make_engine", lambda: Engine())
    pages = await MwxMangabuffProvider().get_pages("https://mangabuff.ru/manga/test/1/1")
    assert "/api/mwx/images/" in pages.pages[0]
    token = pages.pages[0].rsplit("/", 1)[1]
    payload = jwt.decode(token, get_settings().SECRET_KEY, algorithms=["HS256"], audience="mwx-image")
    assert payload["url"] == "https://c3.mangabuff.ru/chapters/test/1.jpeg"


@pytest.mark.asyncio
@pytest.mark.parametrize("status,media,body,expected", [
    (200, "image/jpeg", b"image-bytes", 200),
    (200, "text/html", b"login", 502),
    (302, "image/jpeg", b"", 502),
    (403, "text/html", b"denied", 502),
    (200, "image/jpeg", b"", 502),
    (200, "image/jpeg", b"x" * 20, 502),
])
async def test_proxy_upstream_validation(monkeypatch, status, media, body, expected):
    real_client = httpx.AsyncClient
    provider = chapter_provider_registry.get("mwx-mangabuff")
    def fetch_image(url, chapter):
        if status != 200 or media == "text/html" or not body or len(body) > 16:
            raise ValueError("bad upstream image")
        return body, url, media
    monkeypatch.setattr(provider, "fetch_image", fetch_image)
    app = FastAPI()
    app.include_router(api.router)
    async with real_client(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/images/" + image_token("https://c3.mangabuff.ru/chapters/test.jpg", "https://mangabuff.ru/manga/test/1/1"))
    assert response.status_code == expected
    if expected == 200:
        assert response.content == body
        assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_expired_tampered_and_wrong_audience_tokens():
    app = FastAPI()
    app.include_router(api.router)
    secret = get_settings().SECRET_KEY
    payload = {"url": "https://c3.mangabuff.ru/a.jpg", "chapter": "https://mangabuff.ru/manga/test/1/1", "source": "mwx-mangabuff", "aud": "mwx-image", "exp": int(time.time()) - 30}
    tokens = ["invalid", jwt.encode(payload, secret, algorithm="HS256"),
              jwt.encode({**payload, "exp": int(time.time()) + 300, "aud": "login"}, secret, algorithm="HS256"),
              jwt.encode({**payload, "exp": int(time.time()) + 300}, "wrong-key", algorithm="HS256")]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for token in tokens:
            assert (await client.get("/images/" + token)).status_code == 404


def test_duplicate_detection_checks_localized_and_alternative_names():
    from types import SimpleNamespace
    row = SimpleNamespace(id=1, title="Other name", localized_titles={"ru": "Название"},
                          alt_titles=[{"en": "Unlimited Germancer"}])
    assert matching_titles([row], ["Unlimited Germancer"])
    assert matching_titles([row], ["Название"])
    assert not matching_titles([row], ["Unrelated title"])


@pytest.mark.asyncio
async def test_mangabuff_search_uses_its_mwx_recipe(monkeypatch):
    class Engine:
        def search(self, query):
            assert query == "Бог смерти"
            return [{"title": "Бог смерти", "link": "https://mangabuff.ru/manga/bog-smerti"}]

    monkeypatch.setattr("app.services.chapter_providers.mangabuff.make_engine", lambda: Engine())
    provider = MwxMangabuffProvider()

    assert (await provider.search_titles("Бог смерти"))[0].title == "Бог смерти"
    assert await provider.search_titles("Бог смерти", page=2) == ()


@pytest.mark.asyncio
async def test_mangabuff_image_fetches_are_now_bounded(monkeypatch):
    """This provider was the one with no concurrency guard of any kind."""
    provider = MwxMangabuffProvider()
    provider.limits = SourceLimits.create(html=2, image=2)
    # Built here, not reused: a contended module global would bind to this
    # test's function-scoped loop and break every async test after it.
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(16))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    lock, live, peak = threading.Lock(), 0, 0

    def fetch_image(url, chapter):
        nonlocal live, peak
        with lock:
            live += 1
            peak = max(peak, live)
        time.sleep(0.05)
        with lock:
            live -= 1
        return b"image-bytes", url, "image/jpeg"

    monkeypatch.setattr(provider, "fetch_image", fetch_image)
    app = FastAPI()
    app.include_router(api.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as client:
        responses = await asyncio.gather(*(
            client.get("/images/" + image_token(
                f"https://c3.mangabuff.ru/chapters/{index}.jpg",
                "https://mangabuff.ru/manga/test/1/1"))
            for index in range(5)
        ))
    assert [response.content for response in responses] == [b"image-bytes"] * 5
    assert peak == 2
