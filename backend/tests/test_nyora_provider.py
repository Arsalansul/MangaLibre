import httpx
import pytest

from app.services.chapter_providers.nyora import NyoraDemonicScansChapterProvider


@pytest.mark.asyncio
async def test_nyora_provider_maps_search_chapters_and_proxied_pages():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            assert request.url.params["source_id"] == "parser:DEMONICSCANS"
            return httpx.Response(200, json={"entries": [{
                "url": "https://demonicscans.org/manga/Eleceed",
                "title": "Eleceed",
                "large_cover_url": "https://cover.example/eleceed.jpg",
            }]})
        if request.url.path == "/details":
            return httpx.Response(200, json={"chapters": [{
                "url": "https://demonicscans.org/chaptered.php?manga=1&chapter=7",
                "number": 7.0,
                "volume": 0,
                "title": "Chapter 7",
                "scanlator": "Demonic Scans",
            }]})
        if request.url.path == "/pages":
            return httpx.Response(200, json={"pages": ["/images/opaque-token"]})
        raise AssertionError(f"Unexpected path {request.url.path}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = NyoraDemonicScansChapterProvider(
        base_url="http://bridge:8010",
        public_url="http://localhost:8010",
        client=client,
    )

    candidates = await provider.search_titles("Eleceed")
    assert candidates[0].source_id == "https://demonicscans.org/manga/Eleceed"

    batch = await provider.get_chapters(candidates[0].source_id, languages=frozenset({"en"}))
    assert batch.total == 1
    assert batch.items[0].chapter_number == "7"
    assert batch.items[0].source_id.endswith("chapter=7")
    assert batch.items[0].pages_count == 1
    # Proxied providers must never set external_url, or the reader opens the
    # scanlation site directly instead of the in-app reader.
    assert batch.items[0].external_url is None

    pages = await provider.get_pages(batch.items[0].source_id)
    assert pages.pages == ("http://localhost:8010/images/opaque-token",)
    await client.aclose()


@pytest.mark.asyncio
async def test_nyora_provider_skips_unavailable_language_without_calling_bridge():
    provider = NyoraDemonicScansChapterProvider(
        base_url="http://bridge:8010",
        public_url="http://localhost:8010",
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected call"))),
    )
    result = await provider.get_chapters("irrelevant", languages=frozenset({"ru"}))
    assert result.total == 0
    await provider.client.aclose()
