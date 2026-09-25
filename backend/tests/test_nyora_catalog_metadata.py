"""What Nyora can say about a whole title, and what it deliberately cannot.

The bridge describes a work well enough to recognise it among the titles the
catalogue already holds, and not well enough to be the only record of one --
its covers are loopback URLs into a helper process whose port changes on every
start. These tests pin both halves of that: the description it does give, and
the refusal to let a title be created from it.
"""
import httpx
import pytest

from app.services.chapter_providers.base import may_create_titles
from app.services.chapter_providers.mangadex import MangaDexChapterProvider
from app.services.chapter_providers.mwx import MwxChapterProvider
from app.services.chapter_providers.nyora import NyoraChapterProvider, NyoraSourceSpec


DETAILS = {
    "manga": {
        "url": "01J76XYD4QRG8G6N69W99GE8K0",
        "public_url": "https://readmanga.example/manga/kaiju-no-8",
        "title": "Кайдзю №8",
        "alt_title": "Kaiju No. 8",
        # One entry naming two people, which is how the bridge reports them.
        "authors": ["MATSUMOTO Naoya, Bibi"],
        "tags": [{"key": "action", "title": "Action"},
                 {"key": "sci_fi", "title": "Sci-Fi"},
                 # A counter a broken selector swept up with the tags.
                 {"key": "views", "title": "1 204 318"}],
        "state": "ONGOING",
        "description": "<p>Кафка хочет&nbsp;вступить в&nbsp;Силы обороны.</p>",
        # A per-process loopback port: an address nothing outside that one
        # container run can resolve.
        "cover_url": "http://127.0.0.1:44871/image?u=https%3A%2F%2Fcdn.example%2Fc.jpg",
        "is_nsfw": False,
    },
    "chapters": [{"url": "c/1"}, {"url": "c/2"}, {"url": "c/3"}],
}


def _provider(details=DETAILS):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/details"
        assert request.url.params["source_id"] == "parser:READMANGA_RU"
        return httpx.Response(200, json=details)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return NyoraChapterProvider(
        NyoraSourceSpec.parse("parser:READMANGA_RU@ru"),
        base_url="http://bridge:8010",
        public_url="http://localhost:8000/api/nyora",
        client=client,
    ), client


@pytest.mark.asyncio
async def test_the_bridge_description_arrives_in_the_shared_snapshot_shape():
    provider, client = _provider()
    try:
        found = await provider.catalog_metadata("01J76XYD4QRG8G6N69W99GE8K0")
    finally:
        await client.aclose()
    snapshot = found.snapshot
    # The bridge's own identifier, which is what get_chapters takes back.
    assert found.source_title_id == "01J76XYD4QRG8G6N69W99GE8K0"
    assert snapshot["title"] == "Кайдзю №8"
    assert snapshot["alt_titles"] == ["Кайдзю №8", "Kaiju No. 8"]
    # One string, two people -- split by the same rules the rest of the
    # catalogue uses, so the matcher compares the same names either way.
    assert snapshot["authors"] == ["MATSUMOTO Naoya", "Bibi"]
    assert snapshot["language"] == "ru" and snapshot["languages"] == ["ru"]
    assert snapshot["localized_titles"] == {"ru": "Кайдзю №8"}
    assert snapshot["status"] == "ongoing"
    # Tags arrive as labels and go through the same guard every scraped tag
    # does, so a counter that escaped its container never becomes a filter.
    assert snapshot["genres"] == ["Action", "Sci-Fi"]
    # HTML, entities and all, flattened the way every other source's is.
    assert snapshot["description"] == "Кафка хочет вступить в Силы обороны."
    # The chapter list came back in the same response, so this costs nothing.
    assert snapshot["chapter_count_hint"] == 3
    assert snapshot["external_title_id"] is None
    assert snapshot["credits"] == []


@pytest.mark.asyncio
async def test_a_loopback_cover_is_dropped_rather_than_stored():
    """Storing it would put an unreachable address in front of every reader.

    The port is chosen afresh on each start of the bridge's helper process, so
    the URL is dead the moment it is written -- and it is written into
    `metadata_snapshot`, where a later refresh would compare against it.
    """
    provider, client = _provider()
    try:
        found = await provider.catalog_metadata("01J76XYD4QRG8G6N69W99GE8K0")
    finally:
        await client.aclose()
    assert found.snapshot["cover_image"] is None
    assert "127.0.0.1" not in str(found.snapshot)


@pytest.mark.asyncio
async def test_a_work_the_bridge_cannot_name_is_not_described_at_all():
    """An empty title would match nothing and then be created as "".

    The bridge answers 200 with an empty object for a URL its parser no longer
    recognises, so this is the ordinary shape of a dead entry, not a crash.
    """
    provider, client = _provider({"manga": {}, "chapters": []})
    try:
        with pytest.raises(LookupError):
            await provider.catalog_metadata("gone")
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_a_work_the_bridge_leaves_unnamed_borrows_the_name_it_was_filed_under():
    """MANGAFREAK answers in full and never fills in the title.

    Its parser returns the description, the tags, the cover and the whole
    chapter list, and an empty string where the name belongs -- for every work,
    not for a dead entry. Refusing the answer loses the work; the name the feed
    already filed the candidate under stands in for the one field the source
    will not give.
    """
    details = {"manga": dict(DETAILS["manga"], title=""),
               "chapters": DETAILS["chapters"]}
    provider, client = _provider(details)
    try:
        found = await provider.catalog_metadata(
            "01J76XYD4QRG8G6N69W99GE8K0", fallback_title="Beshari Gurashi"
        )
    finally:
        await client.aclose()
    snapshot = found.snapshot
    assert snapshot["title"] == "Beshari Gurashi"
    assert snapshot["localized_titles"] == {"ru": "Beshari Gurashi"}
    # The names the source did give are still its own, and still come second.
    assert snapshot["alt_titles"] == ["Beshari Gurashi", "Kaiju No. 8"]
    # Everything else in that answer was never in doubt.
    assert snapshot["chapter_count_hint"] == 3
    assert snapshot["genres"] == ["Action", "Sci-Fi"]


@pytest.mark.asyncio
async def test_the_status_a_source_puts_in_the_author_field_is_not_a_person():
    """The same source answers `This is ON-GOING series` where authors belong.

    Stored, it would become one author credited with every work MANGAFREAK
    describes, and the catalogue matcher treats a shared author as evidence
    that two titles are the same one.
    """
    details = {"manga": dict(DETAILS["manga"],
                             authors=["This is ON-GOING series"]),
               "chapters": DETAILS["chapters"]}
    provider, client = _provider(details)
    try:
        found = await provider.catalog_metadata("01J76XYD4QRG8G6N69W99GE8K0")
    finally:
        await client.aclose()
    assert found.snapshot["authors"] == []


@pytest.mark.asyncio
async def test_the_name_the_source_gives_is_never_overridden_by_the_queued_one():
    """The fallback is a last resort, not a preference.

    The queue's name came from a listing page; this one comes from the work's
    own. A source that names the work is always the better authority, and a
    stale candidate must not be able to rename a title it merely pointed at.
    """
    provider, client = _provider()
    try:
        found = await provider.catalog_metadata(
            "01J76XYD4QRG8G6N69W99GE8K0", fallback_title="Wrong Name"
        )
    finally:
        await client.aclose()
    assert found.snapshot["title"] == "Кайдзю №8"
    assert "Wrong Name" not in str(found.snapshot)


@pytest.mark.asyncio
async def test_a_work_with_no_name_anywhere_is_still_not_described():
    """The fallback covers a source that will not name a work it describes.

    It does not cover a work nobody can name: a candidate filed without a name
    cannot exist (`catalog_title` is NOT NULL), so an empty one here means the
    caller passed nothing, and the refusal has to stand.
    """
    provider, client = _provider({"manga": {}, "chapters": []})
    try:
        with pytest.raises(LookupError):
            await provider.catalog_metadata("gone", fallback_title="   ")
    finally:
        await client.aclose()


def test_only_a_source_that_can_stand_alone_may_create_titles():
    """Two different heights of bar, asked as two different questions.

    Nyora implements `catalog_metadata` -- it can describe a title -- and still
    answers no here. Reading the capability as permission is exactly the
    conflation this pair of flags exists to prevent.
    """
    nyora, _ = _provider()
    assert hasattr(nyora, "catalog_metadata")
    assert may_create_titles(nyora) is False
    assert may_create_titles(MangaDexChapterProvider()) is True
    assert MwxChapterProvider.may_create_titles is True
    # A source that never considered the question maps quietly instead of
    # filling the catalogue with rows nobody meant to create.
    assert may_create_titles(object()) is False
