"""How the candidate queue treats a source depending on what it can answer.

The queue is about to hold rows from sources other than MWX, so the question
"may this source describe a whole title?" stops being rhetorical. It is asked
of the provider object, not of the key, which is what these tests pin.
"""
import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.models import Base, MwxCatalogCandidate, SourceTitleMapping, Title
from app.services import mwx_catalog
from app.services.chapter_providers.base import CatalogMetadata
from app.services.mwx_catalog import enrich_mwx_metadata


class _Describing:
    """A source that can answer for a whole title, and may stand alone."""

    key = "mwx-example"
    name = "Example"
    may_create_titles = True

    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.asked = []

    async def catalog_metadata(self, source_title_id, *, fallback_title=None):
        self.asked.append(source_title_id)
        return CatalogMetadata(
            source_title_id=source_title_id, snapshot=self.snapshot, raw={},
        )


class _ChaptersOnly:
    """A source that reports chapters and nothing else -- Nyora today."""

    key = "nyora-example"
    name = "Example"

    async def get_chapters(self, source_title_id, *, languages, limit=100, offset=0):
        raise AssertionError("enrichment must not ask a source for chapters")


class _MappingOnly(_Describing):
    """A source that describes a title but may not be its only record.

    Nyora, whose covers are loopback URLs into a helper process with a fresh
    port on every start -- enough to recognise a work, not enough to be the
    catalogue's sole account of one.
    """

    key = "nyora-example"
    may_create_titles = False


def _snapshot(title):
    return {
        "title": title, "language": "en", "localized_title": title,
        "alt_titles": [title], "description": None, "cover_image": None,
        "status": None, "is_adult": False, "genres": [], "authors": [],
    }


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_a_source_that_only_reports_chapters_is_skipped_not_retried(monkeypatch):
    """Three attempts would all get the same answer, and bury real failures.

    Before the capability was declared, such a source raised AttributeError
    somewhere inside the fetch, which the generic handler counted as a failure
    and rescheduled twice more -- so a source that could never be imported
    produced three identical entries in the failed pile on every pass.
    """
    engine, factory = await _factory()
    monkeypatch.setattr(
        mwx_catalog.chapter_provider_registry, "get", lambda key: _ChaptersOnly()
    )
    try:
        async with factory() as db:
            db.add(MwxCatalogCandidate(
                source_key="nyora-example", source_title_id="opaque-id",
                catalog_title="Whatever", state="pending",
            ))
            await db.commit()

            report = await enrich_mwx_metadata(db)

            candidate = (await db.execute(
                select(MwxCatalogCandidate)
            )).scalar_one()
        assert report["skipped"] == 1
        assert report["failed"] == 0
        assert (candidate.state, candidate.attempts) == ("skipped", 0)
        assert "whole titles" in candidate.error
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_describing_source_is_asked_through_the_capability(monkeypatch):
    """The identity the mapping is keyed by comes back from the provider.

    It is deliberately the provider's own answer rather than the URL the
    candidate was queued with: a source that normalizes or redirects would
    otherwise be mapped under an address its own chapter lookup rejects.
    """
    engine, factory = await _factory()
    provider = _Describing(_snapshot("Loner Life in Another World"))
    monkeypatch.setattr(
        mwx_catalog.chapter_provider_registry, "get", lambda key: provider
    )
    try:
        async with factory() as db:
            title = Title(
                mangadex_id="local:existing", title="Loner Life in Another World",
                alt_titles=["Loner Life in Another World"],
            )
            db.add(title)
            await db.flush()
            db.add(MwxCatalogCandidate(
                source_key="mwx-example", source_title_id="https://example.test/a",
                catalog_title="Loner Life in Another World", state="pending",
            ))
            await db.commit()
            title_id = title.id

            report = await enrich_mwx_metadata(db)

            mapping = (await db.execute(
                select(SourceTitleMapping)
            )).scalar_one()
        assert provider.asked == ["https://example.test/a"]
        assert report["created"] == 0 and report["failed"] == 0
        assert (mapping.title_id, mapping.source_key) == (title_id, "mwx-example")
        assert mapping.source_title_id == "https://example.test/a"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_map_only_source_with_nothing_to_map_onto_creates_no_title(monkeypatch):
    """The third answer the queue needs, between "imported" and "failed".

    Nothing went wrong -- the source answered, the description is good, the
    catalogue simply does not have this work yet. Filing it as a failure would
    spend three attempts on a verdict that cannot change by retrying, and
    creating the title is precisely what this source is not allowed to do.
    """
    engine, factory = await _factory()
    provider = _MappingOnly(_snapshot("A Work Nobody Here Carries"))
    monkeypatch.setattr(
        mwx_catalog.chapter_provider_registry, "get", lambda key: provider
    )
    try:
        async with factory() as db:
            db.add(MwxCatalogCandidate(
                source_key="nyora-example", source_title_id="opaque-id",
                catalog_title="A Work Nobody Here Carries", state="pending",
            ))
            await db.commit()

            report = await enrich_mwx_metadata(db)

            candidate = (await db.execute(select(MwxCatalogCandidate))).scalar_one()
            titles = (await db.execute(select(Title))).scalars().all()
            mappings = (await db.execute(select(SourceTitleMapping))).scalars().all()
        assert (report["unmatched"], report["created"], report["failed"]) == (1, 0, 0)
        assert (candidate.state, candidate.attempts) == ("unmatched", 0)
        assert titles == [] and mappings == []
        # The description is kept so the day this work arrives from a source
        # that may create it, the row can be matched without a second fetch.
        assert candidate.metadata_snapshot["title"] == "A Work Nobody Here Carries"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_map_only_source_still_maps_onto_a_title_we_have(monkeypatch):
    """Mapping is the whole point of enabling such a source.

    The restriction is on creating rows, not on being useful: matched against
    a title the catalogue already holds, this source contributes its chapters
    exactly like any other.
    """
    engine, factory = await _factory()
    provider = _MappingOnly(_snapshot("Kaiju No. 8"))
    monkeypatch.setattr(
        mwx_catalog.chapter_provider_registry, "get", lambda key: provider
    )
    try:
        async with factory() as db:
            title = Title(mangadex_id="local:existing", title="Kaiju No. 8",
                          alt_titles=["Kaiju No. 8"])
            db.add(title)
            await db.flush()
            title_id = title.id
            db.add(MwxCatalogCandidate(
                source_key="nyora-example", source_title_id="opaque-id",
                catalog_title="Kaiju No. 8", state="pending",
            ))
            await db.commit()

            report = await enrich_mwx_metadata(db)

            candidate = (await db.execute(select(MwxCatalogCandidate))).scalar_one()
            mapping = (await db.execute(select(SourceTitleMapping))).scalar_one()
        assert (report["mapped_existing"], report["unmatched"]) == (1, 0)
        assert (candidate.state, candidate.title_id) == ("imported", title_id)
        assert (mapping.title_id, mapping.source_key) == (title_id, "nyora-example")
    finally:
        await engine.dispose()


class _Broken(_Describing):
    """A source whose answer cannot be applied, so the candidate rolls back."""

    key = "mwx-a-broken"

    async def catalog_metadata(self, source_title_id, *, fallback_title=None):
        raise RuntimeError("the page said something we cannot read")


def _count_catalogue_scans(engine) -> list[int]:
    """How many times a pass reads the whole `titles` table.

    A statement selecting from `titles` with no `WHERE` reads all of it: every
    other read in the pass is by id or by identity.
    """
    scans = [0]

    def observe(conn, cursor, statement, parameters, context, executemany):
        flat = " ".join(statement.split()).lower()
        if "from titles" in flat and " where " not in flat:
            scans[0] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    return scans


async def _pass_over_two_sources(monkeypatch, first):
    """One candidate from `first` and one from a source that matches a title.

    Two sources rather than two candidates of one, because the pass draws one
    item per source per wave and would otherwise sleep between them.
    """
    engine, factory = await _factory()
    providers = {"mwx-a-example": first,
                 "mwx-b-example": _Describing(_snapshot("Kaiju No. 8"))}
    monkeypatch.setattr(
        mwx_catalog.chapter_provider_registry, "get", lambda key: providers[key]
    )
    try:
        async with factory() as db:
            title = Title(mangadex_id="local:existing", title="Kaiju No. 8",
                          alt_titles=["Kaiju No. 8"])
            db.add(title)
            await db.flush()
            for source_key in providers:
                db.add(MwxCatalogCandidate(
                    source_key=source_key, source_title_id=f"{source_key}/1",
                    catalog_title="Kaiju No. 8", state="pending",
                ))
            await db.commit()
            title_id = title.id

            scans = _count_catalogue_scans(engine)
            report = await enrich_mwx_metadata(db)

            mappings = (await db.execute(select(SourceTitleMapping))).scalars().all()
        return scans[0], report, title_id, mappings
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_failed_candidate_does_not_cost_the_catalogue_a_second_reading(monkeypatch):
    """A pass reads the catalogue the same number of times however many fail.

    The index used to be rebuilt inside the failure handler, because the pass
    carried live ORM rows that `rollback` expires -- and rebuilding meant
    reading every title in the catalogue again, for each failure, on a queue
    where failures are routine. The index holds strings and ids now, which a
    rollback cannot reach, so the candidate after a failure reads exactly what
    the one before it read.

    Counted against an otherwise identical pass rather than against a number,
    so that changing how often a pass reads the catalogue stays a separate
    question from what a failure adds to it -- which is nothing.
    """
    quiet, _, _, _ = await _pass_over_two_sources(
        monkeypatch, _Describing(_snapshot("Something Else Entirely")))
    noisy, report, title_id, mappings = await _pass_over_two_sources(
        monkeypatch, _Broken({}))

    assert noisy == quiet
    # And the candidate behind the failure is still matched, rather than
    # dragged down with it: the rollback undid one row, not the pass.
    assert (report["failed"], report["mapped_existing"]) == (1, 1)
    assert [(row.title_id, row.source_key) for row in mappings] == [
        (title_id, "mwx-b-example")
    ]


@pytest.mark.asyncio
async def test_two_sources_describing_one_work_in_one_wave_make_one_title(monkeypatch):
    """The second source must find what the first just created.

    A wave holds one candidate per source, so two sites describing the same
    new work are applied back to back. Matching reads the stored name keys
    now, and the keys of a title created a moment ago are only there because
    the creating candidate wrote them in its own transaction -- without that
    the catalogue would acquire a second copy of every work two sites publish
    at once, which is most of them.
    """
    engine, factory = await _factory()
    providers = {"mwx-a-example": _Describing(_snapshot("Sakamoto Days")),
                 "mwx-b-example": _Describing(_snapshot("Sakamoto Days"))}
    monkeypatch.setattr(
        mwx_catalog.chapter_provider_registry, "get", lambda key: providers[key]
    )
    try:
        async with factory() as db:
            for source_key in providers:
                db.add(MwxCatalogCandidate(
                    source_key=source_key, source_title_id=f"{source_key}/1",
                    catalog_title="Sakamoto Days", state="pending",
                ))
            await db.commit()

            report = await enrich_mwx_metadata(db)

            titles = (await db.execute(select(Title))).scalars().all()
            mappings = (await db.execute(select(SourceTitleMapping))).scalars().all()
        assert (report["created"], report["mapped_existing"]) == (1, 1)
        assert [title.title for title in titles] == ["Sakamoto Days"]
        # One work, both sites attached to it.
        assert {row.source_key for row in mappings} == set(providers)
        assert {row.title_id for row in mappings} == {titles[0].id}
    finally:
        await engine.dispose()
