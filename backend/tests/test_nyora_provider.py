import httpx
import pytest

from app.services.chapter_providers.nyora import (
    NyoraChapterProvider,
    NyoraSourceSpec,
    build_nyora_providers,
)


def _provider(spec: str, client: httpx.AsyncClient) -> NyoraChapterProvider:
    return NyoraChapterProvider(
        NyoraSourceSpec.parse(spec),
        base_url="http://bridge:8010",
        public_url="http://localhost:8000/api/nyora",
        client=client,
    )


def test_source_spec_derives_a_stable_key_from_the_source_id():
    # The key is persisted in source_releases.source_key, so it must be derived
    # rather than hand-written: a typo would orphan every stored release.
    assert NyoraSourceSpec.parse("parser:READMANGA_RU@ru").key == "nyora-readmanga-ru"
    assert NyoraSourceSpec.parse("parser:MANGALIB@ru").key == "nyora-mangalib"
    assert NyoraSourceSpec.parse(" parser:SHIRO_DOUJIN@id ").source_id == "parser:SHIRO_DOUJIN"


@pytest.mark.parametrize("spec", ["parser:READMANGA_RU", "parser:X@russian", "@ru", "parser:X@"])
def test_source_spec_rejects_malformed_configuration(spec):
    with pytest.raises(ValueError):
        NyoraSourceSpec.parse(spec)


def test_build_nyora_providers_rejects_a_duplicated_source():
    with pytest.raises(ValueError):
        build_nyora_providers(
            ["parser:READMANGA_RU@ru", "parser:READMANGA_RU@ru"],
            base_url="http://bridge:8010",
            public_url="http://localhost:8000/api/nyora",
        )


@pytest.mark.asyncio
async def test_nyora_provider_maps_search_chapters_and_proxied_pages():
    def handler(request: httpx.Request) -> httpx.Response:
        # Every call must carry the configured source, not a hardcoded one.
        assert request.url.params["source_id"] == "parser:READMANGA_RU"
        if request.url.path == "/search":
            return httpx.Response(200, json={"entries": [{
                "url": "https://readmanga.example/manga/eleceed",
                "title": "Eleceed",
                "large_cover_url": "https://cover.example/eleceed.jpg",
            }]})
        if request.url.path == "/details":
            return httpx.Response(200, json={"chapters": [{
                "url": "https://readmanga.example/eleceed/vol1/7",
                "number": 7.0,
                "volume": 0,
                "title": "Chapter 7",
                "scanlator": "Some Team",
            }]})
        if request.url.path == "/pages":
            return httpx.Response(200, json={"pages": ["/images/opaque-token"]})
        raise AssertionError(f"Unexpected path {request.url.path}")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = _provider("parser:READMANGA_RU@ru", client)
    assert provider.key == "nyora-readmanga-ru"
    assert provider.capabilities.supported_languages == frozenset({"ru"})

    candidates = await provider.search_titles("Eleceed")
    assert candidates[0].source_id == "https://readmanga.example/manga/eleceed"

    batch = await provider.get_chapters(candidates[0].source_id, languages=frozenset({"ru"}))
    assert batch.total == 1
    assert batch.items[0].chapter_number == "7"
    assert batch.items[0].language == "ru"
    assert batch.items[0].pages_count == 1
    # Proxied providers must never set external_url, or the reader opens the
    # scanlation site directly instead of the in-app reader.
    assert batch.items[0].external_url is None

    pages = await provider.get_pages(batch.items[0].source_id)
    # Rebased onto this API's proxy, never onto the bridge: the bridge runs
    # parsers and is not reachable from a browser.
    assert pages.pages == ("http://localhost:8000/api/nyora/images/opaque-token",)
    await client.aclose()


@pytest.mark.asyncio
async def test_nyora_provider_skips_unavailable_language_without_calling_bridge():
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("unexpected call")),
    )
    provider = _provider("parser:READMANGA_RU@ru", client)
    result = await provider.get_chapters("irrelevant", languages=frozenset({"en"}))
    assert result.total == 0
    await client.aclose()
