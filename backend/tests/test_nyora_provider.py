import httpx
import pytest
from datetime import datetime, timezone

from app.services.chapter_providers.base import ReleaseFeedProvider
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
                "upload_date": 1_746_355_230_000,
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
    assert batch.items[0].published_at == datetime.fromtimestamp(
        1_746_355_230, tz=timezone.utc
    )
    # Proxied providers must never set external_url, or the reader opens the
    # scanlation site directly instead of the in-app reader.
    assert batch.items[0].external_url is None

    pages = await provider.get_pages(batch.items[0].source_id)
    # Rebased onto this API's proxy, never onto the bridge: the bridge runs
    # parsers and is not reachable from a browser.
    assert pages.pages == ("http://localhost:8000/api/nyora/images/opaque-token",)
    await client.aclose()


@pytest.mark.asyncio
async def test_nyora_provider_rejects_an_empty_page_list():
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"pages": []})
        ),
    )
    provider = _provider("parser:MANGABALL_EN@en", client)

    with pytest.raises(ValueError, match="returned no chapter pages"):
        await provider.get_pages("68d19b1a8efa5e234975bb62")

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


@pytest.mark.asyncio
async def test_latest_reads_the_updates_feed_rather_than_the_popular_listing():
    def handler(request: httpx.Request) -> httpx.Response:
        # The two listings share nothing on the sources measured, so a release
        # walk that silently landed on /popular would find no new chapter ever.
        if request.url.path == "/popular":
            pytest.fail("list_latest must not fall back to the popular listing")
        assert request.url.path == "/latest"
        assert request.url.params["source_id"] == "parser:WEEBCENTRAL"
        assert request.url.params["page"] == "2"
        return httpx.Response(200, json={"entries": [
            {
                "url": "https://weebcentral.example/series/eleceed",
                "title": "Eleceed",
                "cover_url": "https://cover.example/small.jpg",
                "large_cover_url": "https://cover.example/large.jpg",
            },
            {"title": "No url, skipped"},
        ]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = _provider("parser:WEEBCENTRAL@en", client)
    candidates = await provider.list_latest(page=2)
    assert len(candidates) == 1
    assert candidates[0].source_id == "https://weebcentral.example/series/eleceed"
    assert candidates[0].cover_url == "https://cover.example/large.jpg"
    await client.aclose()


@pytest.mark.asyncio
async def test_latest_on_an_older_bridge_refuses_to_walk_the_popular_listing():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/popular":
            pytest.fail("a bridge without /latest must not be papered over")
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = _provider("parser:WEEBCENTRAL@en", client)
    with pytest.raises(LookupError):
        await provider.list_latest()
    await client.aclose()


@pytest.mark.asyncio
async def test_the_updates_feed_arrives_in_the_shape_a_walker_reads():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/latest"
        return httpx.Response(200, json={"entries": [
            {
                "url": "https://weebcentral.example/series/eleceed",
                "title": "Eleceed",
                "cover_url": "https://cover.example/small.jpg",
            },
        ]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = _provider("parser:WEEBCENTRAL@en", client)
    assert isinstance(provider, ReleaseFeedProvider)
    entries = await provider.latest_releases()
    assert entries[0].candidate.source_id == "https://weebcentral.example/series/eleceed"
    # Kotatsu's `manga.latest` names the works a source just published to, not
    # which chapter it published. Reporting an empty tuple is how the walker
    # learns it must ask -- a guessed chapter identity would let it skip a
    # refresh that was in fact needed.
    assert entries[0].chapters == ()
    await client.aclose()


@pytest.mark.asyncio
async def test_a_bridge_without_the_feed_fails_the_walk_rather_than_emptying_it():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(404)))
    provider = _provider("parser:WEEBCENTRAL@en", client)
    # The refusal must survive the wrapper: a walker that received () here
    # would report a successful pass over a bridge that is simply too old,
    # and a half-finished deploy would look like a quiet week.
    with pytest.raises(LookupError):
        await provider.latest_releases()
    await client.aclose()
