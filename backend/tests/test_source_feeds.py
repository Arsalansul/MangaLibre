"""What a walk of a source's updates page does, and what it refuses to do."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Base,
    LogicalChapter,
    MwxCatalogCandidate,
    SourceRelease,
    SourceTitleMapping,
    Title,
)
from app.services import source_feeds
from app.services.source_sweep import due_mappings
from app.services.chapter_providers.base import (
    FeedEntry,
    SourceChapter,
    SourceTitleCandidate,
)

# What production passes: `main.SWEEP_RETRY_AFTER`. Spelled out rather than
# imported so a test reads as a statement about a week, and so importing
# `main` -- which builds a scheduler -- stays out of this file.
A_WEEK = timedelta(days=7)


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
            FeedEntry(
                candidate=SourceTitleCandidate(
                    source_id=work[0], title=work[1],
                    cover_url="https://example.test/c.jpg",
                ),
                # A third element is a feed that names what it published. Most
                # do not, and then the tuple stays empty -- which is the case
                # every other test in this file exercises.
                chapters=tuple(
                    SourceChapter(
                        source_id=chapter_id, chapter_number=str(number), language="ru",
                    )
                    for number, chapter_id in enumerate(work[2] if len(work) > 2 else (), 1)
                ),
            )
            for work in names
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
    # What the failure *is*, which is the whole question the cooldown turns
    # on. The default is what an unrecognised exception looks like: `classify`
    # reads nothing from it, so it does not excuse the mapping.
    fails_with: BaseException | None = None

    def __init__(self, db):
        self.db = db

    async def sync_title_chapters(self, title_id, source_key=None):
        FakeSync.refreshed.append((title_id, source_key))
        if title_id in FakeSync.fails_for:
            raise FakeSync.fails_with or RuntimeError("source unreadable")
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
    FakeSync.fails_with = None
    monkeypatch.setattr(source_feeds, "SyncService", FakeSync)
    monkeypatch.setattr(
        source_feeds, "chapter_provider_registry",
        FakeRegistry({provider.key: provider for provider in providers}),
    )


async def a_title(db, name, mangadex_id, *, content_rating="safe"):
    title = Title(mangadex_id=mangadex_id, title=name,
                  content_rating=content_rating)
    db.add(title)
    await db.flush()
    return title


@pytest.mark.asyncio
async def test_a_work_the_feed_names_and_we_have_never_seen_is_filed(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)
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
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)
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
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)
        rows = (await db.execute(select(MwxCatalogCandidate))).scalars().all()

    assert report == {"refreshed": 0, "filed": 0, "failed": 0, "up_to_date": 0,
                      "cooling": 0, "sources_failed": []}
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
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)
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
async def test_a_restricted_mapped_title_is_not_refreshed_or_filed_again(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Restricted work")]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(
            db, "Restricted work", "local:restricted", content_rating="explicit"
        )
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        ))
        await db.commit()

        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)
        filed = await db.scalar(select(MwxCatalogCandidate))

    assert FakeSync.refreshed == []
    assert report["refreshed"] == 0
    assert filed is None


@pytest.mark.asyncio
async def test_a_source_that_cannot_be_read_does_not_take_the_others_with_it(monkeypatch):
    broken = FeedProvider("nyora-broken", [], fail_with=LookupError("bridge has no /latest"))
    working = FeedProvider("nyora-working", [[("work-1", "Кайдзю №8")]])
    install(monkeypatch, broken, working)
    _, sessions = await factory()
    async with sessions() as db:
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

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
        await source_feeds.walk_source_feeds(db, retry_after=A_WEEK, pages_per_source=2)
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
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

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
        await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)
        rows = (await db.execute(select(MwxCatalogCandidate))).scalars().all()

    assert source_feeds.feed_source_keys() == ["nyora-test"]
    # The legacy provider stays registered so its saved releases remain
    # readable; polling it would duplicate traffic MWX already makes.
    assert excluded.asked == []
    assert [row.source_key for row in rows] == ["nyora-test"]


async def a_stored_release(db, title, source_key, chapter_id, *, available=True):
    logical = LogicalChapter(title_id=title.id, chapter_number=chapter_id)
    db.add(logical)
    await db.flush()
    db.add(SourceRelease(
        logical_chapter_id=logical.id, source_key=source_key,
        source_chapter_id=chapter_id, language="ru", is_available=available,
    ))


@pytest.mark.asyncio
async def test_a_work_whose_every_release_we_hold_is_not_asked_about(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8", ["ch-120", "ch-121"])]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(db, "Kaiju No. 8", "local:kaiju")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        ))
        await a_stored_release(db, title, "nyora-test", "ch-120")
        await a_stored_release(db, title, "nyora-test", "ch-121")
        await db.commit()
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

    # The feed named what it published and we hold all of it. Asking the source
    # for this title's chapter list would return the list we just proved we
    # have -- and a popular work stays near the top of a feed for days.
    assert FakeSync.refreshed == []
    assert report["refreshed"] == 0
    assert report["up_to_date"] == 1


@pytest.mark.asyncio
async def test_one_release_we_do_not_hold_is_enough_to_ask(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8", ["ch-120", "ch-121"])]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(db, "Kaiju No. 8", "local:kaiju")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        ))
        await a_stored_release(db, title, "nyora-test", "ch-120")
        await db.commit()
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

    # The refresh is the one writer, so it is asked for the whole title rather
    # than for the one chapter: logical chapters, availability and the language
    # counts are all decided there, from a complete list.
    assert FakeSync.refreshed == [(title.id, "nyora-test")]
    assert report["up_to_date"] == 0


@pytest.mark.asyncio
async def test_a_release_the_source_had_dropped_and_named_again_is_news(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8", ["ch-120"])]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(db, "Kaiju No. 8", "local:kaiju")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        ))
        await a_stored_release(db, title, "nyora-test", "ch-120", available=False)
        await db.commit()
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

    # We hold the row, but marked unavailable because the source had stopped
    # listing it. Naming it again says it is back, and only a refresh puts
    # `is_available` right -- readers see the chapter either way.
    assert FakeSync.refreshed == [(title.id, "nyora-test")]
    assert report["up_to_date"] == 0


@pytest.mark.asyncio
async def test_a_stored_release_of_another_source_is_not_ours(monkeypatch):
    provider = FeedProvider("nyora-test", [[("work-1", "Кайдзю №8", ["ch-120"])]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(db, "Kaiju No. 8", "local:kaiju")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        ))
        await a_stored_release(db, title, "mangadex", "ch-120")
        await db.commit()
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

    # Chapter ids are a source's own; two sources can mint the same string and
    # mean different things. Only `uq_source_release_identity` -- the pair --
    # identifies a release.
    assert FakeSync.refreshed == [(title.id, "nyora-test")]
    assert report["up_to_date"] == 0


@pytest.mark.asyncio
async def test_a_page_that_names_one_work_twice_files_it_once(monkeypatch):
    """A feed page lists chapters, so a busy work appears on it more than once.

    Two cards for a work we have never seen used to reach `file_candidate`
    twice, and `file_candidate` only ever inserts. The page's commit then died
    on `uq_mwx_catalog_candidate` -- and it is not inside the try that guards a
    source, so the pass died with it, having filed nothing and refreshed
    nothing. Measured on mangafreak's first page: 91 cards, 87 works, four of
    them named twice.
    """
    provider = FeedProvider("nyora-test", [[
        ("work-1", "Кайдзю №8", ["ch-120"]),
        ("work-1", "Кайдзю №8", ["ch-121"]),
    ]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)
        filed = (await db.execute(select(MwxCatalogCandidate))).scalars().all()

    assert report["filed"] == 1
    assert [row.source_title_id for row in filed] == ["work-1"]


@pytest.mark.asyncio
async def test_the_newer_chapter_on_a_repeated_card_is_not_hidden(monkeypatch):
    """Merged, not deduplicated: the cards differ in what they published.

    Keeping the first card and dropping the rest would have been the shorter
    fix, and it would have answered "we hold ch-120, so this work has nothing
    new" while the page was saying on its second line that ch-121 exists. A
    missed chapter is worse than the crash it replaces, because nothing
    reports it.
    """
    provider = FeedProvider("nyora-test", [[
        ("work-1", "Кайдзю №8", ["ch-120"]),
        ("work-1", "Кайдзю №8", ["ch-121"]),
    ]])
    install(monkeypatch, provider)
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_title(db, "Kaiju No. 8", "local:kaiju")
        db.add(SourceTitleMapping(
            title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        ))
        await a_stored_release(db, title, "nyora-test", "ch-120")
        await db.commit()
        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

    assert FakeSync.refreshed == [(title.id, "nyora-test")]
    assert report["up_to_date"] == 0
    # Once, not once per card: the refresh reads the source's whole chapter
    # list, so asking twice would be the same answer at twice the cost.
    assert report["refreshed"] == 1


async def a_mapped_work(db, *, failed_at=None):
    """One title the feed will name, mapped, optionally already cooling."""
    title = await a_title(db, "Kaiju No. 8", "local:kaiju")
    db.add(SourceTitleMapping(
        title_id=title.id, source_key="nyora-test", source_title_id="work-1",
        chapter_refresh_failed_at=failed_at,
    ))
    await db.commit()
    return title


async def stamped_at(db):
    """The column, read past the identity map.

    `record_failure` writes with a Core `update()` -- the ORM object the test
    added is not told -- so reading the attribute would answer with what the
    test wrote rather than with what the pass did.
    """
    return await db.scalar(select(SourceTitleMapping.chapter_refresh_failed_at))


@pytest.mark.asyncio
async def test_a_mapping_serving_a_cooldown_is_not_asked_again(monkeypatch):
    """The point of the entry: the feed used to ask regardless, every pass.

    A doomed title near the top of an active source was asked on every pass
    forever, and because the feed spends the source's budget before the sweep
    runs, the sweep -- which does stamp -- never got far enough down its queue
    to reach it.
    """
    install(monkeypatch, FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]]))
    _, sessions = await factory()
    now = datetime(2026, 5, 1, tzinfo=timezone.utc)
    async with sessions() as db:
        await a_mapped_work(db, failed_at=now - timedelta(days=2))

        report = await source_feeds.walk_source_feeds(
            db, retry_after=A_WEEK, now=now
        )
        filed = await db.scalar(select(MwxCatalogCandidate))

    assert report["cooling"] == 1
    assert FakeSync.refreshed == []
    # Still a work we carry. A cooling entry dropped from the mapped set would
    # take the "never seen" path and file a second candidate row for a title
    # that is already mapped -- every pass, for as long as it kept cooling.
    assert filed is None


@pytest.mark.asyncio
async def test_a_cooldown_older_than_the_window_has_expired(monkeypatch):
    """Otherwise the fix above is not a cooldown but a grave."""
    install(monkeypatch, FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]]))
    _, sessions = await factory()
    now = datetime(2026, 5, 1, tzinfo=timezone.utc)
    async with sessions() as db:
        title = await a_mapped_work(db, failed_at=now - A_WEEK - timedelta(hours=1))

        report = await source_feeds.walk_source_feeds(
            db, retry_after=A_WEEK, now=now
        )

    assert report["cooling"] == 0
    assert FakeSync.refreshed == [(title.id, "nyora-test")]


@pytest.mark.asyncio
async def test_a_failure_we_cannot_read_is_held_against_the_mapping(monkeypatch):
    """`classify` returns None here, and None must not mean "not its fault".

    The two deserve opposite defaults: an unstamped mapping is drawn first
    again next pass and every pass after, so one undiagnosed row would plug
    the queue for good.
    """
    install(monkeypatch, FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]]))
    _, sessions = await factory()
    now = datetime(2026, 5, 1, tzinfo=timezone.utc)
    async with sessions() as db:
        title = await a_mapped_work(db)
        FakeSync.fails_for = {title.id}

        report = await source_feeds.walk_source_feeds(
            db, retry_after=A_WEEK, now=now
        )

        assert report["failed"] == 1
        assert await stamped_at(db) is not None
        # Stopped, not parked: only a person clears the other column.
        assert await db.scalar(select(SourceTitleMapping.chapter_refresh_error)) is None


@pytest.mark.asyncio
async def test_a_site_that_never_answered_costs_the_mapping_nothing(monkeypatch):
    """MangaPDF behind Cloudflare is why `source_failures` exists.

    A source unreachable for a day would otherwise cool off every mapping it
    owns, one per pass, and empty itself in about a week.
    """
    install(monkeypatch, FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]]))
    _, sessions = await factory()
    async with sessions() as db:
        title = await a_mapped_work(db)
        FakeSync.fails_for = {title.id}
        FakeSync.fails_with = httpx.ConnectError("site is down")

        report = await source_feeds.walk_source_feeds(db, retry_after=A_WEEK)

        assert report["failed"] == 1
        assert await stamped_at(db) is None


@pytest.mark.asyncio
async def test_the_stamp_the_feed_writes_is_the_one_the_sweep_reads(monkeypatch):
    """One column, one window -- which is the whole design of this change.

    Two windows on one timestamp would make it mean whichever pass wrote
    last, and the shorter one would keep silently voiding the longer.
    """
    install(monkeypatch, FeedProvider("nyora-test", [[("work-1", "Кайдзю №8")]]))
    _, sessions = await factory()
    now = datetime(2026, 5, 1, tzinfo=timezone.utc)
    async with sessions() as db:
        title = await a_mapped_work(db)
        FakeSync.fails_for = {title.id}
        drawn = dict(limit=10, min_age=timedelta(hours=24), retry_after=A_WEEK)

        assert await due_mappings(db, "nyora-test", now=now, **drawn) != []
        await source_feeds.walk_source_feeds(db, retry_after=A_WEEK, now=now)

        assert await due_mappings(db, "nyora-test", now=now, **drawn) == []
        # And it is the window that expires it, not the pass that wrote it.
        later = now + A_WEEK + timedelta(hours=1)
        assert await due_mappings(db, "nyora-test", now=later, **drawn) != []
