"""Which routes are still holding a pooled connection while they wait.

A session does not hold a connection because it is open. It holds one from its
first query until the transaction ends -- `commit` or `rollback` -- and checks
another out on the next query. Measured against the site's own engine:

    fresh session 0 | after a select 1 | after commit 0 | after a select 1

That is why `db.in_transaction()` is the assertion in this file: it is true
exactly while a connection is checked out. Counting sessions, the way
`test_release_pages_route.py` does, only works where the route opens its own;
here the request session stays open and merely goes idle, and an idle session
is what we want.

What the tests are guarding. Every route in `teams.py` sits behind
`require_team_member`, which takes `Depends(get_db)` and runs two queries of
its own -- so by the first line of any handler a connection is already checked
out, and it stays out across whatever the handler does next. For the upload
routes that is a bucket; for `lookup_external_titles` it is somebody else's
website. Enough of those at once and readers get `DB_POOL_TIMEOUT` rendered as
a 500, which is the outage `get_source_release_pages` was rewritten for.

`test_team_titles.py` carries the sibling of these: the cover mirror is
connection-free only because the commit above it happens to be last, and
that accident is pinned where the catalogue fixtures already live.
"""
import io
import zipfile

import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import uploads as uploads_api
from app.api.teams import add_release_pages, upload_chapter, upload_team_avatar
from app.api.uploads import get_page_bytes
from app.core.config import Settings
from app.core.team_auth import require_team_member
from app.database.session import async_session
from app.models.models import (
    Base,
    ChapterPage,
    LogicalChapter,
    SourceRelease,
    Team,
    TeamMember,
    Title,
    User,
)
from app.services.storage import LocalDiskStorage
from fastapi import UploadFile


def _settings() -> Settings:
    return Settings(SECRET_KEY="test-only")


def _image(size=(4, 6)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size).save(buffer, "PNG")
    return buffer.getvalue()


def _archive(pages: int) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for index in range(pages):
            zip_file.writestr(f"{index}.png", _image())
    return buffer.getvalue()


def _upload(data: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, size=len(data))


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _fixture(db, *, slug="scans"):
    team = Team(slug=slug, name=f"{slug} team")
    user = User(username="member", email="member@example.com", hashed_password="x")
    title = Title(mangadex_id=f"md-{slug}", title="Title", alt_titles=[])
    db.add_all([team, user, title])
    await db.flush()
    db.add(TeamMember(team_id=team.id, user_id=user.id, role="owner"))
    await db.commit()
    return team, user, title


async def _release(db, title, *, team_id=None, pages_count=0):
    """A release hangs off a logical chapter, never off a title directly."""
    logical = LogicalChapter(title_id=title.id, chapter_number="1", volume_number="")
    db.add(logical)
    await db.flush()
    release = SourceRelease(
        logical_chapter_id=logical.id,
        source_key="local",
        source_chapter_id=f"ch-{logical.id}",
        language="ru",
        team_id=team_id,
        pages_count=pages_count,
        is_available=True,
    )
    db.add(release)
    await db.commit()
    return release


class _Watching(LocalDiskStorage):
    """A real storage backend that notes what the session was doing per put.

    Real rather than a double because the routes under test read back what they
    wrote; the only addition is the observation.
    """

    def __init__(self, path, db):
        super().__init__(path, public_origin="https://example.org")
        self._db = db
        self.in_transaction = []

    async def put(self, key, data, content_type):
        self.in_transaction.append(self._db.in_transaction())
        await super().put(key, data, content_type)


@pytest.mark.asyncio
async def test_the_membership_check_hands_its_connection_back_before_the_route_runs():
    """One line in `team_auth.py`, and the reason every test below can pass.

    FastAPI caches `get_db` per request, so the session the check runs on *is*
    the session the handler receives. Without the release, nothing a handler
    does afterwards can give the connection back, however careful the handler
    is.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, member, _ = await _fixture(db)

            assert (await require_team_member(team.slug, member, db)).id == team.id
            assert db.in_transaction() is False
            # The loaded team survives it: `expire_on_commit=False`, pinned
            # below, is what keeps this from becoming an async lazy load.
            assert [link for link in team.links] == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_avatar_reaches_the_bucket_with_no_transaction_open(tmp_path):
    """The simplest of the upload routes: it queries nothing of its own.

    Which is exactly why it is worth a test. Before the release in
    `require_team_member` this route held a connection for the whole upload
    without a single line of its own being at fault, and reading the handler
    would never have shown it.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, member, _ = await _fixture(db)
            storage = _Watching(tmp_path, db)
            await require_team_member(team.slug, member, db)

            result = await upload_team_avatar(
                _upload(_image(), "a.png"), team, db, storage
            )

            assert storage.in_transaction == [False]
            assert result["avatar_url"].endswith(".png")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_appending_pages_holds_no_transaction_across_the_uploads(tmp_path):
    """A loop of puts, which is the longest hold in this file after a chapter.

    Three files rather than one, because the interesting failure is a release
    that happens once and then a query inside the loop quietly checking the
    connection back out for the rest of it.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, member, title = await _fixture(db)
            release = await _release(db, title, team_id=team.id)
            storage = _Watching(tmp_path, db)
            await require_team_member(team.slug, member, db)

            await add_release_pages(
                release.id,
                [_upload(_image(), f"{index}.png") for index in range(3)],
                team,
                db,
                storage,
                _settings(),
            )

            assert storage.in_transaction == [False, False, False]
            assert (await db.get(SourceRelease, release.id)).pages_count == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_chapter_upload_holds_no_transaction_across_the_archive(tmp_path):
    """The worst case in this file, and the reason for the rest of it.

    An archive is twenty-odd round trips to the bucket, and the route around
    them writes a logical chapter, a release, a mapping and the page rows --
    so the obvious fix, releasing the connection and getting on with it, is
    the one thing that cannot be done here: a commit before the pages exist
    publishes a chapter with no pages in it. The bytes go to storage first
    instead, and the rows are written afterwards in one transaction.

    Three pages rather than one: a release that happens once and then a query
    inside the loop taking the connection back out is exactly the shape this
    is watching for.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, member, title = await _fixture(db)
            storage = _Watching(tmp_path, db)
            await require_team_member(team.slug, member, db)

            result = await upload_chapter(
                _upload(_archive(3), "chapter.cbz"),
                title.id, "1", "ru", None, team, db, storage, _settings(),
            )

            assert storage.in_transaction == [False, False, False]
            assert result["pages_count"] == 3
            assert (await db.get(SourceRelease, result["release_id"])).pages_count == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_page_bytes_route_is_done_with_the_database_before_the_file(
        monkeypatch, tmp_path):
    """The one reader-facing route in the list, and the busiest.

    Every page of every chapter a team uploaded here comes through it, so it is
    where holding a slot costs the most. It opens its own session for the same
    reason `get_source_release_pages` does, which is why the count is of live
    sessions rather than of a transaction.

    The fixture session is closed before the route is called: StaticPool would
    otherwise hand the route the same connection and hide the thing under test.
    """
    engine, factory = await _factory()
    live = set()

    class _Counted:
        def __init__(self):
            self._session = factory()

        async def __aenter__(self):
            live.add(id(self))
            return await self._session.__aenter__()

        async def __aexit__(self, *exc):
            live.discard(id(self))
            return await self._session.__aexit__(*exc)

    monkeypatch.setattr(uploads_api, "async_session", _Counted)
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    open_while_reading = []
    read = storage.read

    async def watched(key):
        open_while_reading.append(len(live))
        return await read(key)

    monkeypatch.setattr(storage, "read", watched)
    try:
        async with factory() as db:
            _, _, title = await _fixture(db)
            release = await _release(db, title, pages_count=1)
            data = _image()
            key = "pages/ch-1/0000.png"
            await storage.put(key, data, "image/png")
            page = ChapterPage(
                release_id=release.id, position=0, storage_key=key,
                content_hash="a" * 64, content_type="image/png",
                byte_size=len(data), width=4, height=6,
            )
            db.add(page)
            await db.commit()
            page_id = page.id

        served = await get_page_bytes(page_id, "a" * 64, storage)

        assert served.status_code == 200
        assert open_while_reading == [0]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_request_session_does_not_expire_its_rows_on_commit():
    """Every release in this file is a commit, and this is what makes it safe.

    If `expire_on_commit` ever flips to the default, the next attribute read
    after a release becomes a lazy load on an async session -- which raises
    rather than waits, turning a latency fix into a 500 on every upload route.
    """
    assert async_session.kw["expire_on_commit"] is False
