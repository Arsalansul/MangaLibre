"""Chapter pages from MangaDex reach the reader through this site.

Two halves, and the seam between them is the point of the whole change. The
provider writes a URL that holds only what never expires -- the chapter id and
the file name -- and the endpoint resolves that pair against the chapter's own
At-Home manifest at request time. Nothing ephemeral is ever written into a
link, and nothing outside the manifest can be fetched.
"""
import asyncio

import httpx
import pytest

from app.api import mangadex as api
from app.services import image_proxy
from app.services.chapter_providers.mangadex import MangaDexChapterProvider

CHAPTER = "0f9f4bd1-4c0a-4a0e-8e2d-6a1a5d6ed4f1"
HASH = "b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6"
PAYLOAD = {
    "baseUrl": "https://cmdxxx.mangadex.network",
    "chapter": {"hash": HASH, "data": ["1-aaa.png", "2-bbb.png", "3-ccc.png"]},
}

# The streaming path deliberately does not decode the body -- MangaDex's own
# CDN is not the trust question MWX's eighteen scraped hosts are -- so these
# are just bytes with a PNG signature on the front.
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4


class FakeClient:
    """Stands in for the module's pooled SourceImageClient."""

    def __init__(self, handler):
        self._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        )

    def get(self):
        return self._client


def image_handler(request, *, status=200, content_type="image/png", body=PNG, headers=None):
    return httpx.Response(
        status, content=body,
        headers={"content-type": content_type, **(headers or {})},
    )


async def drain(response):
    return b"".join([chunk async for chunk in response.body_iterator])


@pytest.fixture
def wired(monkeypatch):
    """Everything the route needs except the decision under test."""
    seen = {}

    async def at_home(chapter_id):
        seen["chapter_id"] = chapter_id
        return PAYLOAD

    async def resolves(url):
        seen["dns"] = url

    monkeypatch.setattr(api.mangadex_service, "get_chapter_pages", at_home)
    # The suite has no network, and a real getaddrinfo for a node name that
    # does not exist would turn every case below into the same 502.
    monkeypatch.setattr(image_proxy, "check_public_dns_async", resolves)
    return seen


def use_upstream(monkeypatch, handler):
    monkeypatch.setattr(api, "_client", FakeClient(handler))


# --------------------------------------------------------------- the provider

@pytest.mark.asyncio
async def test_pages_are_addresses_on_this_site(monkeypatch):
    class Client:
        async def get_chapter_pages(self, chapter_id):
            return PAYLOAD

    pages = await MangaDexChapterProvider(Client()).get_pages(CHAPTER)

    assert pages.pages == (
        f"/api/mangadex/images/{CHAPTER}/1-aaa.png",
        f"/api/mangadex/images/{CHAPTER}/2-bbb.png",
        f"/api/mangadex/images/{CHAPTER}/3-ccc.png",
    )


@pytest.mark.asyncio
async def test_the_ephemeral_node_never_reaches_the_reader(monkeypatch):
    """The At-Home base URL and hash are good for about fifteen minutes.

    A page list outlives them -- it is cached, and a reader keeps a tab open
    far longer than that -- so neither may appear in a URL the browser keeps.
    """
    class Client:
        async def get_chapter_pages(self, chapter_id):
            return PAYLOAD

    pages = await MangaDexChapterProvider(Client()).get_pages(CHAPTER)

    assert not any("mangadex.network" in page or HASH in page for page in pages.pages)


@pytest.mark.asyncio
async def test_an_empty_chapter_is_an_empty_list():
    class Client:
        async def get_chapter_pages(self, chapter_id):
            return {"baseUrl": "https://x.mangadex.network", "chapter": {"hash": HASH, "data": []}}

    assert (await MangaDexChapterProvider(Client()).get_pages(CHAPTER)).pages == ()


def test_the_provider_now_declares_itself_proxied():
    """Pages come from this origin, which is what allows_proxying means."""
    assert MangaDexChapterProvider.capabilities.allows_proxying is True


# --------------------------------------------------------------- the endpoint

@pytest.mark.asyncio
async def test_a_listed_page_is_relayed(wired, monkeypatch):
    requested = {}

    def handler(request):
        requested["url"] = str(request.url)
        return image_handler(request)

    use_upstream(monkeypatch, handler)
    response = await api.mangadex_page(CHAPTER, "2-bbb.png")

    assert requested["url"] == f"https://cmdxxx.mangadex.network/data/{HASH}/2-bbb.png"
    assert await drain(response) == PNG
    assert response.media_type == "image/png"
    # The same as the MWX and Nyora page routes, deliberately: a chapter
    # image is a third party's bytes, and how long one may sit on a reader's
    # disk is a decision that should read the same in all three places.
    assert response.headers["cache-control"] == "private, max-age=300"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.asyncio
async def test_an_unlabelled_body_is_served_as_jpeg(wired, monkeypatch):
    """Some At-Home nodes answer application/octet-stream; /data/ is JPEG."""
    use_upstream(monkeypatch, lambda r: image_handler(r, content_type="application/octet-stream"))

    response = await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert response.media_type == "image/jpeg"


@pytest.mark.asyncio
async def test_a_page_the_chapter_does_not_list_is_not_fetched(wired, monkeypatch):
    """The manifest, not the path, decides what this endpoint will fetch.

    Without this the route is an open proxy for anything under the node's
    /data/<hash>/ prefix.
    """
    def handler(request):  # pragma: no cover - reaching it is the failure
        raise AssertionError(f"fetched {request.url}")

    use_upstream(monkeypatch, handler)
    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, "999-zzz.png")

    assert caught.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("file_name", [
    "../../../etc/passwd",
    "..%2f..%2fsecret.png",
    ".hidden",
    "",
])
async def test_traversal_shapes_are_refused(wired, monkeypatch, file_name):
    def handler(request):  # pragma: no cover - reaching it is the failure
        raise AssertionError(f"fetched {request.url}")

    use_upstream(monkeypatch, handler)
    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, file_name)

    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_a_chapter_id_that_is_not_a_uuid_never_reaches_mangadex(monkeypatch):
    async def at_home(chapter_id):  # pragma: no cover - reaching it is the failure
        raise AssertionError("asked At-Home about a non-chapter")

    monkeypatch.setattr(api.mangadex_service, "get_chapter_pages", at_home)
    with pytest.raises(Exception) as caught:
        await api.mangadex_page("not-a-uuid", "1-aaa.png")

    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_a_node_outside_mangadex_is_refused(monkeypatch):
    """At-Home is community-run, but always under mangadex.network/.org."""
    async def at_home(chapter_id):
        return {"baseUrl": "https://attacker.example", "chapter": PAYLOAD["chapter"]}

    monkeypatch.setattr(api.mangadex_service, "get_chapter_pages", at_home)
    monkeypatch.setattr(image_proxy, "check_public_dns_async", lambda url: asyncio.sleep(0))

    def handler(request):  # pragma: no cover - reaching it is the failure
        raise AssertionError(f"fetched {request.url}")

    use_upstream(monkeypatch, handler)
    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert caught.value.status_code == 502


@pytest.mark.asyncio
async def test_a_document_pretending_to_be_a_page_is_refused(wired, monkeypatch):
    use_upstream(monkeypatch, lambda r: image_handler(
        r, content_type="text/html", body=b"<html>nope</html>"))

    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert caught.value.status_code == 502


@pytest.mark.asyncio
async def test_an_oversized_page_is_refused_before_it_is_downloaded(wired, monkeypatch):
    """Content-Length is the cheap check; the running count backs it up."""
    use_upstream(monkeypatch, lambda r: httpx.Response(200, headers={
        "content-type": "image/jpeg",
        "content-length": str(api.settings.MANGADEX_IMAGE_MAX_BYTES + 1),
    }, content=b""))

    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert caught.value.status_code == 502


@pytest.mark.asyncio
async def test_a_node_that_is_gone_is_a_404_not_an_outage(wired, monkeypatch):
    use_upstream(monkeypatch, lambda r: httpx.Response(404))

    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_a_dead_node_does_not_crash_the_request(wired, monkeypatch):
    def handler(request):
        raise httpx.ConnectTimeout("node is gone", request=request)

    use_upstream(monkeypatch, handler)
    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert caught.value.status_code == 502


@pytest.mark.asyncio
async def test_a_dead_at_home_lookup_is_an_outage(monkeypatch):
    async def at_home(chapter_id):
        raise httpx.ConnectTimeout("api.mangadex.org is gone")

    monkeypatch.setattr(api.mangadex_service, "get_chapter_pages", at_home)
    with pytest.raises(Exception) as caught:
        await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert caught.value.status_code == 502


@pytest.mark.asyncio
async def test_the_concurrency_slot_is_returned_after_the_last_byte(wired, monkeypatch):
    """Held until the body is drained, not until the head arrives.

    Releasing at the head would bound how many fetches are starting, which is
    not the thing that costs egress or memory.
    """
    use_upstream(monkeypatch, image_handler)
    free = api._slots._value

    response = await api.mangadex_page(CHAPTER, "1-aaa.png")
    assert api._slots._value == free - 1

    await drain(response)
    assert api._slots._value == free


@pytest.mark.asyncio
async def test_a_refused_page_does_not_leak_the_slot(wired, monkeypatch):
    use_upstream(monkeypatch, lambda r: image_handler(r, content_type="text/html"))
    free = api._slots._value

    with pytest.raises(Exception):
        await api.mangadex_page(CHAPTER, "1-aaa.png")

    assert api._slots._value == free
