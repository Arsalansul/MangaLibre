"""What a walk of a source's updates page does, and what it refuses to do."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, MwxCatalogCandidate, SourceTitleMapping, Title
from app.services import source_feeds
from app.services.chapter_providers.base import FeedEntry, SourceTitleCandidate


class FakeRegistry:
    def __init__(self, providers):
        self.providers = providers

    def keys(self):
        return tuple(self.providers)

    def get(self, key):
        return self.providers[key]


class FeedProvider:
    """A source whose updates page is whatever the test hands it."""

    def __init__(self, key, pages, fail_with=None):
        self.key = key
        self.pages = pages
        self.fail_with = fail_with
        self.asked = []

    async def latest_releases(self, *, page: int = 1):
        self.asked.append(page)
        if self.fail_with is not None:
            raise self.fail_with
        names = self.pages[page - 1] if page <= len(self.pages) else []
        return tuple(
            FeedEntry(candidate=SourceTitleCandidate(
                source_id=source_id, title=title, cover_url="https://example.test/c.jpg",
            ))
            for source_id, title in names
        )


class ChaptersOnlyProvider:
    """A source that has no updates page at all."""

    def __init__(self, key):
        self.key = key

    async def get_chapters(self, source_title_id, *, languages, limit=100, offset=0):
        raise NotImplementedError


class FakeSync:
    """Stands in for the one writer, and records who it was asked about."""

    refreshed: list[tuple[int, str]] = []
    fails_for: set[int] = set()

    def __init__(self, db):
        self.db = db

    async def sync_title_chapters(self, title_id, source_key=None):
        FakeSync.refreshed.append((title_id, source_key))
        if title_id in FakeSync.fails_for:
            raise RuntimeError("source unreadable")
        return 1


async def factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def install(monkeypatch, *providers):
    FakeSync.refreshed = []
    FakeSync.fails_for = set()
    monkeypatch.setattr(source_feeds, "SyncService", FakeSync)
    monkeypatch.setattr(
        source_feeds, "chapter_provider_registry",
        FakeRegistry({provider.key: provider for provider in providers}),
    )


async def a_title(db, name, mangadex_id):
    title = Title(mangadex_id=mangadex_id, title=name)
    db.add(title)
    await db.flush()
    return title


@pytest.mark.asyncio
async def test_a_work_the_feed_names_and_we_have_never_seen_is_filed(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        report = await source_feeds.walk_source_feeds(db)
        candidate = await db.scalar(select(MwxCatalogCandidate))

    assert report["filed"] == 1
    assert candidate.source_key == "nyora-test"
    assert candidate.source_title_id == "work-1"
    assert candidate.catalog_title == "Кайдзю №8"
    # `pending` and nothing more inventive: every reader of this column filters
    # on a fixed set of names, so a state of the feed's own would be a row the
    # enrichment pass and the ambiguity queue both look straight past.
    assert candidate.state == "pending"
    # The walker files; it does not decide. Matching a candidate to a title is
    # one job in one place, and this is not it.
    assert FakeSync.refreshed == []


@pytest.mark.asyncio
async def test_a_work_we_already_map_is_refreshed_not_filed(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(db, "Kaiju No. 8", "local:kaiju")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        ))
        await db.commit()
        report = await source_feeds.walk_source_feeds(db)
        filed = await db.scalar(select(MwxCatalogCandidate))

    assert report["refreshed"] == 1
    assert FakeSync.refreshed == [(title.id, "nyora-test")]
    assert filed is None


@pytest.mark.asyncio
async def test_a_candidate_we_already_hold_is_left_exactly_as_it_was(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        db.add(MwxCatalogCandidate(
            source_key="nyora-test", source_title_id="work-1",
            catalog_title="Кайдзю №8", state="unmatched",
            metadata_snapshot={"title": "Кайдзю №8"},
        ))
        await db.commit()
        report = await source_feeds.walk_source_feeds(db)
        rows = (await db.execute(select(MwxCatalogCandidate))).scalars().all()

    assert report == {"refreshed": 0, "filed": 0, "failed": 0, "sources_failed": []}
    assert len(rows) == 1
    # Not put back to `pending`: the row already carries what the source said,
    # and reopening it would make the enrichment pass fetch the site again for
    # an answer that has not changed.
    assert rows[0].state == "unmatched"
    assert rows[0].metadata_snapshot == {"title": "Кайдзю №8"}


@pytest.mark.asyncio
async def test_a_mapping_a_human_has_not_cleared_is_not_refreshed(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(db, "Kaiju No. 8", "local:kaiju")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
            chapter_refresh_error="markup we cannot read",
        ))
        await db.commit()
        report = await source_feeds.walk_source_feeds(db)
        filed = await db.scalar(select(MwxCatalogCandidate))

    # A structural parser failure is terminal until someone clears it by hand.
    # Retrying it every time the source publishes is exactly the hammering the
    # stored error exists to prevent.
    assert FakeSync.refreshed == []
    assert report["refreshed"] == 0
    # And it is not filed as a new candidate either: the work is mapped, the
    # mapping is just broken, and a second row for it would be a duplicate.
    assert filed is None


@pytest.mark.asyncio
async def test_a_source_that_cannot_be_read_does_not_take_the_others_with_it(monkeypatch):
    broken = FeedProvider("nyora-broken", [], fail_with=LookupError("bridge has no /latest"))
    working = FeedProvider("nyora-working", [[("work-1", "Кайдзю №8")]])
    install(monkeypatch, broken, working)
    _, sessions = await factory()
    async with sessions() as db:
        report = await source_feeds.walk_source_feeds(db)

    # A source that cannot be read is a failure to report, not a source that
    # published nothing -- an old bridge answering 404 would otherwise look
    # like a quiet week forever.
    assert report["sources_failed"] == [
        {"source": "nyora-broken", "error": "bridge has no /latest"}
    ]
    assert report["filed"] == 1


@pytest.mark.asyncio
async def test_a_page_of_nothing_new_ends_the_walk(monkeypatch):
    provider = FeedProvider("nyora-test", [
        [("work-1", "Кайдзю №8")],
        [("work-2", "Ванпанчмен")],
    ])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        db.add(MwxCatalogCandidate(
            source_key="nyora-test", source_title_id="work-1",
            catalog_title="Кайдзю №8", state="pending",
        ))
        await db.commit()
        await source_feeds.walk_source_feeds(db, pages_per_source=2)
        rows = (await db.execute(select(MwxCatalogCandidate))).scalars().all()

    # Page one held only a work already filed and decided about. Deeper pages
    # are older still, so there is nothing further back this pass would act on
    # -- and every page not asked for is a request the source does not serve.
    assert provider.asked == [1]
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_a_source_that_keeps_failing_is_left_alone_until_next_pass(monkeypatch):
    provider = FeedProvider("nyora-test", [[
        (f"work-{index}", f"Работа {index}") for index in range(1, 6)
    ]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        for index in range(1, 6):
            title = await a_title(db, f"Work {index}", f"local:w{index}")
            db.add(SourceTitleMapping(
                title_id=title.id, source_key="nyora-test",
                source_title_id=f"work-{index}",
            ))
        await db.commit()
        FakeSync.fails_for = {1, 2, 3, 4, 5}
        report = await source_feeds.walk_source_feeds(db)

    # Three in a row means the site is down, not that three titles are odd.
    assert report["failed"] == source_feeds.FAILURES_BEFORE_DROPPING_SOURCE
    assert len(FakeSync.refreshed) == source_feeds.FAILURES_BEFORE_DROPPING_SOURCE


@pytest.mark.asyncio
async def test_only_the_sources_with_a_feed_are_asked(monkeypatch):
    with_feed = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]])
    without = ChaptersOnlyProvider("mwx-example")
    excluded = FeedProvider("nyora-weebcentral", [[("work-2", "Ванпанчмен")]])
    install(monkeypatch, with_feed, without, excluded)
    _, sessions = await factory()
    async with sessions() as db:
        await source_feeds.walk_source_feeds(db)
        rows = (await db.execute(select(MwxCatalogCandidate))).scalars().all()

    assert source_feeds.feed_source_keys() == ["nyora-test"]
    # The legacy provider stays registered so its saved releases remain
    # readable; polling it would duplicate traffic MWX already makes.
    assert excluded.asked == []
    assert [row.source_key for row in rows] == ["nyora-test"]
