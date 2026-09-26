"""The team HTTP API, exercised through the endpoint functions themselves.

Routes are called directly rather than through a client, the way the rest of
this suite does it: the interesting behaviour is in the transaction and in the
storage side effects, neither of which a request round trip would show better.
"""
import io
import zipfile

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.admin import (
    TeamVerificationRequest,
    add_team_member,
    create_team,
    list_team_members,
    remove_team_member,
    search_users,
    set_team_verification,
)
from app.api.teams import (
    add_release_pages,
    list_teams,
    upload_team_avatar,
    delete_release,
    delete_release_page,
    list_release_pages,
    reorder_release_pages,
    update_release,
    upload_chapter,
)
from app.api import uploads as uploads_api
from app.api.uploads import get_page_bytes, get_team_image_bytes
from app.api.users import get_me
from app.core.config import Settings
from app.core.team_auth import require_team_member
from app.schemas.schemas import (
    PageOrderRequest,
    TeamCreateRequest,
    TeamMemberRequest,
    TeamReleaseUpdate,
)
from app.models.models import (
    Base,
    ChapterPage,
    LogicalChapter,
    SourceRelease,
    SourceTitleMapping,
    Team,
    TeamMember,
    Title,
    User,
)
from app.services.storage import LocalDiskStorage


def _settings() -> Settings:
    return Settings(SECRET_KEY="test-only")


def _image(size=(4, 6)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size).save(buffer, "PNG")
    return buffer.getvalue()


def _archive(names) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for name in names:
            zip_file.writestr(name, _image())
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


async def _fixture(db, *, slug="scans", username="member"):
    """One team with one member and one title to upload against."""
    team = Team(slug=slug, name=f"{slug} team")
    user = User(username=username, email=f"{username}@example.com", hashed_password="x")
    title = Title(mangadex_id=f"md-{slug}", title="Title", alt_titles=[])
    db.add_all([team, user, title])
    await db.flush()
    db.add(TeamMember(team_id=team.id, user_id=user.id, role="owner"))
    await db.commit()
    return team, user, title


@pytest.mark.asyncio
async def test_membership_decides_who_may_manage_a_team(tmp_path):
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, member, _ = await _fixture(db)
            outsider = User(username="reader", email="reader@example.com", hashed_password="x")
            admin = User(username="root", email="root@example.com", hashed_password="x", is_admin=True)
            db.add_all([outsider, admin])
            await db.commit()

            assert (await require_team_member(team.slug, member, db)).id == team.id
            # An admin created the team in the first place and has to be able to
            # repair it, so membership is not asked of them.
            assert (await require_team_member(team.slug, admin, db)).id == team.id

            with pytest.raises(HTTPException) as forbidden:
                await require_team_member(team.slug, outsider, db)
            assert forbidden.value.status_code == 403

            with pytest.raises(HTTPException) as missing:
                await require_team_member("nobody", member, db)
            assert missing.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_upload_creates_pages_a_logical_chapter_and_the_local_mapping(tmp_path):
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team, _, title = await _fixture(db)
            created = await upload_chapter(
                file=_upload(_archive(["9.png", "10.png", "1.png"]), "chapter.cbz"),
                title_id=title.id,
                chapter_number="12",
                language="ru",
                name="Начало",
                team=team,
                db=db,
                storage=storage,
                settings=_settings(),
            )
            assert created["pages_count"] == 3

            release = await db.get(SourceRelease, created["release_id"])
            logical = await db.get(LogicalChapter, release.logical_chapter_id)
            assert release.source_key == "local"
            assert release.pages_count == 3
            # The credit the reader sees: the provider passes it through untouched.
            assert release.translator == team.name
            assert logical.chapter_number == "12"
            # An upload never writes the volume: the field is shared with every
            # other source's release of this chapter.
            assert logical.volume_number == ""

            mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == "local"
            ))
            assert mapping.source_title_id == str(title.id)

            pages = await list_release_pages(release.id, team, db, storage)
            # Natural sort, not lexicographic: 10 comes after 9.
            assert [page.position for page in pages] == [0, 1, 2]
            keys = list(await db.scalars(
                select(ChapterPage.storage_key).where(ChapterPage.release_id == release.id)
            ))
            assert all(storage.path_for(key).exists() for key in keys)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_release_another_team_owns_is_not_found(tmp_path):
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            mine, _, title = await _fixture(db)
            theirs, _, _ = await _fixture(db, slug="others", username="other")
            created = await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id,
                chapter_number="1",
                language="ru",
                name=None,
                team=mine,
                db=db,
                storage=storage,
                settings=_settings(),
            )

            # 404, never 403: confirming the release exists is not ours to do.
            for call in (
                list_release_pages(created["release_id"], theirs, db, storage),
                delete_release(created["release_id"], theirs, db, storage),
            ):
                with pytest.raises(HTTPException) as error:
                    await call
                assert error.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_deleting_a_release_removes_the_stored_objects(tmp_path):
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team, _, title = await _fixture(db)
            created = await upload_chapter(
                file=_upload(_archive(["1.png", "2.png"]), "c.cbz"),
                title_id=title.id,
                chapter_number="4",
                language="ru",
                name=None,
                team=team,
                db=db,
                storage=storage,
                settings=_settings(),
            )
            keys = list(await db.scalars(
                select(ChapterPage.storage_key).where(ChapterPage.release_id == created["release_id"])
            ))
            assert keys and all(storage.path_for(key).exists() for key in keys)

            await delete_release(created["release_id"], team, db, storage)

            assert await db.get(SourceRelease, created["release_id"]) is None
            assert not any(storage.path_for(key).exists() for key in keys)
            # The logical chapter outlives the release: read progress hangs off it.
            assert await db.scalar(select(LogicalChapter.id)) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reordering_and_deleting_pages_keep_positions_contiguous(tmp_path):
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team, _, title = await _fixture(db)
            created = await upload_chapter(
                file=_upload(_archive(["1.png", "2.png", "3.png"]), "c.cbz"),
                title_id=title.id,
                chapter_number="5",
                language="ru",
                name=None,
                team=team,
                db=db,
                storage=storage,
                settings=_settings(),
            )
            release_id = created["release_id"]
            pages = await list_release_pages(release_id, team, db, storage)
            reversed_ids = [page.id for page in reversed(pages)]

            reordered = await reorder_release_pages(
                release_id, PageOrderRequest(page_ids=reversed_ids), team, db, storage
            )
            assert [page.id for page in reordered] == reversed_ids
            assert [page.position for page in reordered] == [0, 1, 2]

            with pytest.raises(HTTPException) as partial:
                await reorder_release_pages(
                    release_id, PageOrderRequest(page_ids=reversed_ids[:2]), team, db, storage
                )
            assert partial.value.status_code == 400

            await delete_release_page(release_id, reversed_ids[1], team, db, storage)
            left = await list_release_pages(release_id, team, db, storage)
            assert [page.position for page in left] == [0, 1]
            # The reader's progress bar counts against pages_count.
            assert (await db.get(SourceRelease, release_id)).pages_count == 2

            appended = await add_release_pages(
                release_id,
                [_upload(_image(), "extra.png")],
                team,
                db,
                storage,
                _settings(),
            )
            assert [page.position for page in appended] == [0, 1, 2]
            assert (await db.get(SourceRelease, release_id)).pages_count == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_renumbering_repoints_the_release_at_another_logical_chapter(tmp_path):
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team, _, title = await _fixture(db)
            created = await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id,
                chapter_number="7",
                language="ru",
                name=None,
                team=team,
                db=db,
                storage=storage,
                settings=_settings(),
            )
            original = (await db.get(SourceRelease, created["release_id"])).logical_chapter_id

            updated = await update_release(
                created["release_id"], TeamReleaseUpdate(chapter_number="7.5"), team, db
            )

            assert updated.chapter_number == "7.5"
            moved = await db.get(SourceRelease, created["release_id"])
            assert moved.logical_chapter_id != original
            # The old chapter stays: other sources may still hang off it.
            assert await db.get(LogicalChapter, original) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_page_bytes_need_the_matching_hash(monkeypatch, tmp_path):
    """The route opens its own session, so the fixture's must be shut first.

    `get_page_bytes` takes no `db`: it reads one row and then reads a file, and
    a request-scoped session would hold a pooled connection for both (see
    `tests/test_connection_lifetime.py`). That makes the module-level
    `async_session` the thing under test, which is why it is patched here --
    otherwise the route reaches whatever DATABASE_URL the environment carries.
    StaticPool is also why the fixture session is closed before the call: left
    open, it would hand the route its own connection and hide the difference.
    """
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    monkeypatch.setattr(uploads_api, "async_session", factory)
    try:
        async with factory() as db:
            team, _, title = await _fixture(db)
            created = await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id,
                chapter_number="1",
                language="ru",
                name=None,
                team=team,
                db=db,
                storage=storage,
                settings=_settings(),
            )
            page = await db.scalar(
                select(ChapterPage).where(ChapterPage.release_id == created["release_id"])
            )
            page_id, content_hash = page.id, page.content_hash

        served = await get_page_bytes(page_id, content_hash, storage)
        assert served.status_code == 200
        assert served.media_type == "image/png"
        assert served.headers["Cache-Control"] == "public, max-age=31536000, immutable"

        # The path is the cache key, so a stale hash must never be answered
        # with the current bytes.
        with pytest.raises(HTTPException) as mismatch:
            await get_page_bytes(page_id, "0" * 64, storage)
        assert mismatch.value.status_code == 404

        with pytest.raises(HTTPException) as unknown:
            await get_page_bytes(page_id + 999, content_hash, storage)
        assert unknown.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_users_me_carries_the_team_list():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, member, _ = await _fixture(db)
            outsider = User(username="reader", email="reader@example.com", hashed_password="x")
            db.add(outsider)
            await db.commit()

            mine = await get_me(member, db)
            theirs = await get_me(outsider, db)

            assert [(entry.slug, entry.role) for entry in mine.teams] == [(team.slug, "owner")]
            assert theirs.teams == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_team_avatar_is_stored_and_served_back(tmp_path):
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team, _, _ = await _fixture(db)

            result = await upload_team_avatar(_upload(_image(), "avatar.png"), team, db, storage)

            assert result["avatar_url"].startswith(
                f"https://example.org/api/uploads/teams/{team.id}/avatar/"
            )
            filename = result["avatar_url"].rsplit("/", 1)[-1]
            served = await get_team_image_bytes(team.id, "avatar", filename, storage)
            assert served.status_code == 200
            assert served.media_type == "image/png"

            with pytest.raises(HTTPException) as wrong_kind:
                await get_team_image_bytes(team.id, "logo", filename, storage)
            assert wrong_kind.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_team_image_row_carries_no_origin(tmp_path):
    """Moving the site to another domain must not mean rewriting the rows."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, _, _ = await _fixture(db)
            old = LocalDiskStorage(tmp_path, public_origin="https://old.example")

            await upload_team_avatar(_upload(_image(), "avatar.png"), team, db, old)

            stored = await db.scalar(select(Team.avatar_url).where(Team.id == team.id))
            assert stored.startswith(f"/api/uploads/teams/{team.id}/avatar/")
            moved = LocalDiskStorage(tmp_path, public_origin="https://new.example")
            listing = await list_teams(1, 24, db, moved)
            assert listing.items[0].avatar_url == f"https://new.example{stored}"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_admin_creates_a_team_with_its_first_owner():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            admin = User(username="root", email="root@example.com", hashed_password="x", is_admin=True)
            owner = User(username="lead", email="lead@example.com", hashed_password="x")
            db.add_all([admin, owner])
            await db.commit()

            created = await create_team(
                TeamCreateRequest(slug="new-scans", name="New Scans", owner_user_id=owner.id), admin, db
            )

            assert (created.slug, created.chapters_count) == ("new-scans", 0)
            members = await list_team_members("new-scans", admin, db)
            assert [(m.username, m.role) for m in members] == [("lead", "owner")]

            with pytest.raises(HTTPException) as taken:
                await create_team(
                    TeamCreateRequest(slug="new-scans", name="Other", owner_user_id=owner.id), admin, db
                )
            assert taken.value.status_code == 409
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_admin_membership_and_verification_are_editable():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team, owner, _ = await _fixture(db)
            admin = User(username="root", email="root@example.com", hashed_password="x", is_admin=True)
            helper = User(username="helper", email="helper@example.com", hashed_password="x")
            db.add_all([admin, helper])
            await db.commit()

            await add_team_member(team.slug, TeamMemberRequest(user_id=helper.id, role="editor"), admin, db)
            members = await list_team_members(team.slug, admin, db)
            # Owners first, whatever the usernames happen to sort like.
            assert [(m.username, m.role) for m in members] == [("member", "owner"), ("helper", "editor")]

            verified = await set_team_verification(team.slug, TeamVerificationRequest(is_verified=True), admin, db)
            assert verified["is_verified"] is True

            await remove_team_member(team.slug, helper.id, admin, db)
            assert [m.username for m in await list_team_members(team.slug, admin, db)] == ["member"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_user_search_matches_part_of_a_username():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            admin = User(username="root", email="root@example.com", hashed_password="x", is_admin=True)
            db.add_all([
                admin,
                User(username="alpha-scans", email="a@example.com", hashed_password="x"),
                User(username="beta", email="b@example.com", hashed_password="x"),
            ])
            await db.commit()

            found = await search_users("scan", 20, admin, db)

            assert [user.username for user in found] == ["alpha-scans"]
            # An empty query still lists everyone, bounded by the limit. The form
            # no longer leans on it -- it waits for two characters -- but a
            # bounded listing is the sane answer to an empty search, not an error.
            assert len(await search_users("", 20, admin, db)) == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_upload_leaves_the_volume_another_source_recorded(tmp_path):
    """The volume hangs off the logical chapter, which every source shares."""
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team, _, title = await _fixture(db)
            db.add(LogicalChapter(title_id=title.id, chapter_number="4", volume_number="2"))
            await db.commit()

            created = await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id,
                chapter_number="4",
                language="ru",
                name=None,
                team=team,
                db=db,
                storage=storage,
                settings=_settings(),
            )
            release = await db.get(SourceRelease, created["release_id"])
            logical = await db.get(LogicalChapter, release.logical_chapter_id)
            assert logical.volume_number == "2"

            # Editing the release cannot reach it either: the field is gone from
            # the payload, so a stray value is dropped rather than applied.
            await update_release(
                created["release_id"],
                TeamReleaseUpdate.model_validate({"name": "Глава", "volume_number": "9"}),
                team,
                db,
            )
            await db.refresh(logical)
            assert logical.volume_number == "2"
    finally:
        await engine.dispose()
