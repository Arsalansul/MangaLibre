"""Bringing in a title the catalogue has never carried.

Two things are being checked here and they are easy to confuse. One is the
outside metadata catalogue: given a Shikimori payload, do we end up with the
fields this database uses. The other is what happens to the Title row
afterwards -- who may create one, that it does not collide with a MangaDex row,
and that the catalogue filters can still see it.

A third, added later: a team may also give an existing title a name the
catalogue never had, which is a smaller edit to a shared row and has its own
rules about what may be overwritten.

Shikimori is never actually called: every test hands the client a transport that
answers from a literal payload, so the suite stays offline and the payload stays
readable next to the assertion about it.
"""
import io
import json
import zipfile

import httpx
import pytest
from fastapi import HTTPException, UploadFile
from pydantic import ValidationError
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import teams as teams_api
from app.api.catalog import _refresh_and_import_relations
from app.api.teams import (
    add_title_names,
    create_team_title,
    external_title_draft,
    lookup_external_titles,
    upload_chapter,
    upload_title_cover,
)
from app.core.config import Settings
from app.models.models import (
    Base,
    Genre,
    LogicalChapter,
    SourceRelease,
    SourceTitleMapping,
    Team,
    Title,
    is_local_title,
)
from app.schemas.schemas import TeamTitleCreate, TeamTitleNames
from app.services.storage import LocalDiskStorage
from app.services.title_metadata import ShikimoriCatalogue

BASE = "https://shikimori.test"

SEARCH_PAYLOAD = [
    {
        "id": 4088,
        "name": "Ookiku Furikabutte",
        "russian": "Крупный замах",
        "kind": "manga",
        "aired_on": "2003-09-25",
        "image": {"original": "/system/mangas/original/4088.jpg", "preview": "/p.jpg"},
    },
    # Unusable rows are dropped rather than turned into blank options.
    {"name": "no id here"},
]

DETAIL_PAYLOAD = {
    "id": 4088,
    "name": "Ookiku Furikabutte",
    "russian": "Крупный замах",
    # The detail endpoint answers these two as arrays, and as an array holding
    # a single null when it has no such name. Copied from a live response.
    "english": ["Big Windup!"],
    "japanese": ["おおきく振りかぶって"],
    "synonyms": ["Oofuri"],
    "kind": "manhwa",
    "status": "released",
    "aired_on": "2003-09-25",
    "description": "Мотидзуки [character=1 идёт] в новую школу.",
    "genres": [
        {"id": 1, "name": "Comedy", "russian": "Комедия", "kind": "genre"},
        {"id": 2, "name": "Shounen", "russian": "Сёнэн", "kind": "demographic"},
    ],
    "image": {"original": "/system/mangas/original/4088.jpg"},
}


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


def _catalogue(handler) -> ShikimoriCatalogue:
    return ShikimoriCatalogue(
        BASE,
        user_agent="tests",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True),
    )


def _answers(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/api/mangas":
        return httpx.Response(200, json=SEARCH_PAYLOAD)
    if path == "/api/mangas/4088":
        return httpx.Response(200, json=DETAIL_PAYLOAD)
    if path.startswith("/system/mangas/"):
        return httpx.Response(200, content=_image(), headers={"content-type": "image/png"})
    return httpx.Response(404, json={})


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _team(db, *, verified=True, slug="scans") -> Team:
    team = Team(slug=slug, name="Scans", is_verified=verified)
    db.add(team)
    await db.commit()
    return team


def _draft(**overrides) -> TeamTitleCreate:
    payload = {
        "title": "Крупный замах",
        "type": "manhwa",
        "status": "completed",
        "year": 2003,
        "genres": ["Comedy", "Shounen"],
        "source": "shikimori",
        "source_id": "4088",
    }
    payload.update(overrides)
    return TeamTitleCreate.model_validate(payload)


@pytest.mark.asyncio
async def test_the_catalogue_payload_becomes_fields_this_database_uses():
    catalogue = _catalogue(_answers)
    try:
        candidates = await catalogue.search("замах")
        assert len(candidates) == 1
        # The Russian name is the one a Russian-language team searches for, so
        # it is the one shown; the romaji stays as the disambiguator beside it.
        assert candidates[0].name == "Крупный замах"
        assert candidates[0].original_name == "Ookiku Furikabutte"
        assert candidates[0].year == 2003
        assert candidates[0].cover_url == f"{BASE}/system/mangas/original/4088.jpg"

        draft = await catalogue.fetch("4088")
        assert draft.type == "manhwa"
        assert draft.status == "completed"
        assert draft.localized_titles == {"ru": "Крупный замах", "en": "Big Windup!"}
        assert draft.alt_titles == ["Big Windup!", "Ookiku Furikabutte", "おおきく振りかぶって", "Oofuri"]
        # Shikimori's own markup is stripped: the team is editing prose, not BBCode.
        assert draft.description == "Мотидзуки в новую школу."
        # English names, because that is what slugifies onto the seeded rows.
        assert draft.genres == ["Comedy", "Shounen"]

        assert await catalogue.fetch("999") is None
    finally:
        await catalogue.aclose()


@pytest.mark.asyncio
async def test_an_unknown_kind_or_status_falls_back_rather_than_inventing_one():
    def light_novel(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={**DETAIL_PAYLOAD, "kind": "light_novel", "status": "anons"})

    catalogue = _catalogue(light_novel)
    try:
        draft = await catalogue.fetch("4088")
    finally:
        await catalogue.aclose()
    # Nothing else in the database uses a type outside these three, and an
    # announced work is closer to ongoing than to anything else on offer.
    assert draft.type == "manga"
    assert draft.status == "ongoing"


@pytest.mark.asyncio
async def test_a_missing_name_and_a_missing_cover_are_absences_not_values():
    """What Shikimori sends when it has neither.

    A name it does not know is an array holding a null, not an empty array and
    not an absent key; a cover it does not have is a real URL to a grey
    placeholder. Both once made it through as if they were the real thing.
    """

    def bare(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            **DETAIL_PAYLOAD,
            "english": [None],
            "japanese": [None],
            "synonyms": [],
            "image": {"original": "/assets/globals/missing_original.jpg"},
        })

    catalogue = _catalogue(bare)
    try:
        draft = await catalogue.fetch("4088")
    finally:
        await catalogue.aclose()

    # The romaji name stands in for the English one rather than an empty string.
    assert draft.localized_titles == {"ru": "Крупный замах", "en": "Ookiku Furikabutte"}
    assert draft.alt_titles == ["Ookiku Furikabutte"]
    assert draft.cover_url is None


@pytest.mark.asyncio
async def test_only_a_verified_team_may_bring_in_a_title(monkeypatch):
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team = await _team(db, verified=False)
            settings = Settings(SECRET_KEY="test-only")

            for call in (
                lookup_external_titles("замах", team, settings),
                external_title_draft("4088", team, settings),
                create_team_title(_draft(), team, db, LocalDiskStorage("/tmp", public_origin=""), settings),
            ):
                with pytest.raises(HTTPException) as refused:
                    await call
                assert refused.value.status_code == 403

            team.is_verified = True
            await db.commit()
            found = await lookup_external_titles("замах", team, settings)
            assert [item.source_id for item in found.items] == ["4088"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_created_title_is_an_ordinary_row_in_the_seeded_genres(monkeypatch, tmp_path):
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team = await _team(db)
            # The rows init_db seeds: Russian names, English slugs.
            db.add_all([Genre(name="Комедия", slug="comedy"), Genre(name="Сёнэн", slug="shounen")])
            await db.commit()

            created = await create_team_title(_draft(), team, db, storage, Settings(SECRET_KEY="test-only"))

            title = await db.get(Title, created.id)
            # Not a MangaDex id, but a value in the column every join is built on.
            assert is_local_title(title.mangadex_id)
            assert title.type == "manhwa" and title.year == 2003
            # Passing the English name in landed on the Russian-named seeded row
            # rather than creating a second "Comedy" nobody filters by.
            assert sorted(genre.name for genre in created.genres) == ["Комедия", "Сёнэн"]
            assert await db.scalar(select(Genre).where(Genre.slug == "comedy")) is not None
            assert len(list(await db.scalars(select(Genre)))) == 2

            mapping = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == "shikimori"
            ))
            assert mapping.source_title_id == "4088"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_two_teams_looking_up_the_same_work_do_not_get_two_titles(monkeypatch, tmp_path):
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    settings = Settings(SECRET_KEY="test-only")
    try:
        async with factory() as db:
            first = await _team(db, slug="one")
            second = await _team(db, slug="two")
            created = await create_team_title(_draft(), first, db, storage, settings)

            with pytest.raises(HTTPException) as conflict:
                await create_team_title(_draft(), second, db, storage, settings)
            assert conflict.value.status_code == 409
            # The message names the row, because the second team's next move is
            # to upload against it rather than to try a different name.
            assert str(created.id) in conflict.value.detail
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_cover_is_mirrored_rather_than_hotlinked(monkeypatch, tmp_path):
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team = await _team(db)
            created = await create_team_title(
                _draft(cover_url=f"{BASE}/system/mangas/original/4088.jpg"),
                team, db, storage, Settings(SECRET_KEY="test-only"),
            )
            title = await db.get(Title, created.id)
            await db.refresh(title)
            assert title.cover_image.startswith(f"/api/uploads/titles/{title.id}/cover/")
            # The path is stored bare and the origin is applied on the way out.
            assert created.cover_image.endswith(title.cover_image)
            assert storage.path_for(f"titles/{title.id}/cover-{title.cover_image.rsplit('/', 1)[1]}").exists()

            replaced = await upload_title_cover(title.id, _upload(_image((8, 8)), "c.png"), team, db, storage)
            assert replaced.cover_image != created.cover_image
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_cover_mirror_runs_after_the_title_is_committed(monkeypatch, tmp_path):
    """Connection-free by accident, so pinned rather than trusted.

    `create_team_title` commits and only then mirrors the cover -- which
    downloads somebody else's image and uploads it to our own storage. A
    session holds its pooled connection from its first query until the
    transaction ends, so the commit is what keeps that whole round trip off the
    pool. Nothing in the code says it has to stay last: a query added between
    the commit and the mirror would hold a slot across both halves, and no
    other test in this suite would notice.

    See `tests/test_connection_lifetime.py` for the rest of this argument.
    """
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    try:
        async with factory() as db:
            in_transaction = []

            class _Watching(LocalDiskStorage):
                async def put(self, key, data, content_type):
                    in_transaction.append(db.in_transaction())
                    await super().put(key, data, content_type)

            storage = _Watching(tmp_path, public_origin="https://example.org")
            team = await _team(db)

            await create_team_title(
                _draft(cover_url=f"{BASE}/system/mangas/original/4088.jpg"),
                team, db, storage, Settings(SECRET_KEY="test-only"),
            )

            assert in_transaction == [False]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_cover_from_anywhere_but_the_catalogue_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team = await _team(db)
            created = await create_team_title(
                # A URL the team could put in the payload themselves. Fetching it
                # would make this endpoint fetch any address a member names.
                _draft(cover_url="https://elsewhere.test/cover.jpg"),
                team, db, storage, Settings(SECRET_KEY="test-only"),
            )
            assert created.cover_image is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_local_title_counts_the_chapters_only_we_have(monkeypatch, tmp_path):
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    settings = Settings(SECRET_KEY="test-only")
    try:
        async with factory() as db:
            team = await _team(db)
            created = await create_team_title(_draft(), team, db, storage, settings)
            title = await db.get(Title, created.id)
            assert title.chapter_counts_by_language == {}

            for number in ("1", "2"):
                await upload_chapter(
                    file=_upload(_archive(["1.png"]), "c.cbz"),
                    title_id=title.id, chapter_number=number, language="ru",
                    name=None, team=team, db=db, storage=storage, settings=settings,
                )
            await db.refresh(title)
            # Without this the "at least N chapters" filter counts zero and the
            # title never appears in the catalogue it was just added to.
            assert title.chapter_counts_by_language == {"ru": 2}
            assert title.available_chapter_languages == ["ru"]
            assert title.chapter_count_hint == 2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_mangadex_title_keeps_the_counts_its_sync_wrote(tmp_path):
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    try:
        async with factory() as db:
            team = await _team(db)
            title = Title(
                mangadex_id="md-1", title="Naruto", alt_titles=[],
                chapter_counts_by_language={"ru": 700}, available_chapter_languages=["ru"],
            )
            db.add(title)
            await db.commit()

            await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id, chapter_number="1", language="ru",
                name=None, team=team, db=db, storage=storage, settings=Settings(SECRET_KEY="test-only"),
            )
            await db.refresh(title)
            # Recounting from our one upload would tell the catalogue this title
            # has a single chapter, which is the sync's answer to overwrite.
            assert title.chapter_counts_by_language == {"ru": 700}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_deleting_the_last_chapter_takes_the_count_back_down(monkeypatch, tmp_path):
    monkeypatch.setattr(teams_api, "_catalogue", lambda settings: _catalogue(_answers))
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    settings = Settings(SECRET_KEY="test-only")
    try:
        async with factory() as db:
            team = await _team(db)
            created = await create_team_title(_draft(), team, db, storage, settings)
            title = await db.get(Title, created.id)
            uploaded = await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id, chapter_number="1", language="ru",
                name=None, team=team, db=db, storage=storage, settings=settings,
            )
            await teams_api.delete_release(uploaded["release_id"], team, db, storage)
            await db.refresh(title)
            assert title.chapter_counts_by_language == {}
            # The logical chapter stays: read progress is recorded against it.
            assert await db.scalar(select(LogicalChapter).where(LogicalChapter.title_id == title.id)) is not None
            assert await db.scalar(select(SourceRelease)) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_the_similar_titles_refresh_leaves_a_local_title_alone(monkeypatch):
    """There is no upstream row to read, so asking would 404 on every request."""
    def explode(*args, **kwargs):
        raise AssertionError("MangaDex must not be asked about a title it never had")

    monkeypatch.setattr("app.api.catalog.mangadex_service.get_manga_detail", explode)
    assert await _refresh_and_import_relations(1, "local:0123456789abcdef") is None


@pytest.mark.asyncio
async def test_a_team_names_a_title_the_catalogue_left_in_romaji(monkeypatch, tmp_path):
    """The reason the endpoint exists.

    MangaDex carries plenty of works under a romaji name and nothing else, and
    such a title is invisible to a reader searching in Russian. The team
    translating it knows the name; once it is written the display name changes
    with it and the search column follows by trigger.
    """
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    settings = Settings(SECRET_KEY="test-only")
    try:
        async with factory() as db:
            team = await _team(db)
            title = Title(mangadex_id="md-1", title="Oneul man Saneun Gisa",
                          localized_titles={"en": "The Knight Who Lives Today"}, alt_titles=[])
            db.add(title)
            await db.commit()
            await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id, chapter_number="1", language="ru",
                name=None, team=team, db=db, storage=storage, settings=settings,
            )

            response = await add_title_names(
                title.id,
                TeamTitleNames(
                    localized_titles={"ru": " Рыцарь, живущий одним днём "},
                    alt_titles=["Рыцарь одного дня", "  ", "Oneul man Saneun Gisa"],
                ),
                team, db,
            )

            assert response.localized_titles["ru"] == "Рыцарь, живущий одним днём"
            assert response.localized_titles["en"] == "The Knight Who Lives Today"
            # Blank entries are nothing, and a name the title already answers to
            # is not worth a second copy in what search reads.
            assert response.alt_titles == ["Рыцарь одного дня"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_name_the_title_already_has_is_not_one_team_s_to_replace(monkeypatch, tmp_path):
    """One row, every reader, no record of who wrote what.

    Overwriting would let a team rename a work for the whole catalogue with no
    way back, so an occupied language is refused and the team is told which.
    """
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    settings = Settings(SECRET_KEY="test-only")
    try:
        async with factory() as db:
            team = await _team(db)
            title = Title(mangadex_id="md-2", title="Naruto",
                          localized_titles={"ru": "Наруто"}, alt_titles=[])
            db.add(title)
            await db.commit()
            await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id, chapter_number="1", language="ru",
                name=None, team=team, db=db, storage=storage, settings=settings,
            )

            with pytest.raises(HTTPException) as refused:
                await add_title_names(
                    title.id, TeamTitleNames(localized_titles={"ru": "Наруто Узумаки"}), team, db,
                )
            assert refused.value.status_code == 409
            assert "ru" in refused.value.detail

            await db.refresh(title)
            assert title.localized_titles == {"ru": "Наруто"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_title_the_team_never_touched_is_not_theirs_to_name():
    """Hosting a chapter on it is the whole claim, and it is the same relation
    the public team page publishes as this team's titles."""
    engine, factory = await _factory()
    try:
        async with factory() as db:
            team = await _team(db)
            title = Title(mangadex_id="md-3", title="Bleach", localized_titles={}, alt_titles=[])
            db.add(title)
            await db.commit()

            with pytest.raises(HTTPException) as refused:
                await add_title_names(
                    title.id, TeamTitleNames(localized_titles={"ru": "Блич"}), team, db,
                )
            # 404, not 403: whether another team uploads there is not ours to say.
            assert refused.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_only_a_verified_team_may_name_a_title(tmp_path):
    """A name is a catalogue entry every reader sees, same as a whole title."""
    engine, factory = await _factory()
    storage = LocalDiskStorage(tmp_path, public_origin="https://example.org")
    settings = Settings(SECRET_KEY="test-only")
    try:
        async with factory() as db:
            team = await _team(db, verified=False)
            title = Title(mangadex_id="md-4", title="Berserk", localized_titles={}, alt_titles=[])
            db.add(title)
            await db.commit()
            await upload_chapter(
                file=_upload(_archive(["1.png"]), "c.cbz"),
                title_id=title.id, chapter_number="1", language="ru",
                name=None, team=team, db=db, storage=storage, settings=settings,
            )

            with pytest.raises(HTTPException) as refused:
                await add_title_names(
                    title.id, TeamTitleNames(localized_titles={"ru": "Берсерк"}), team, db,
                )
            assert refused.value.status_code == 403
    finally:
        await engine.dispose()


def test_a_name_needs_a_language_the_site_reads_in():
    with pytest.raises(ValidationError):
        TeamTitleNames(localized_titles={"xx": "Название"})
    # Blank is an absence, not a name, and it must not occupy the language.
    assert TeamTitleNames(localized_titles={"ru": "   "}).localized_titles == {}


def test_the_payload_shapes_in_this_file_match_what_shikimori_sends():
    """A guard on the fixtures, not on the code.

    These payloads were copied from a live response; keeping them valid JSON
    with the keys the parser reads is what makes the tests above mean anything.
    """
    for payload in (DETAIL_PAYLOAD, SEARCH_PAYLOAD[0]):
        assert json.loads(json.dumps(payload))["id"]
        assert payload["image"]["original"].startswith("/system/mangas/")

    # The shapes themselves, spelled out, because a fixture that models a list
    # as a string is exactly the mismatch that reached production once already.
    assert isinstance(DETAIL_PAYLOAD["english"], list)
    assert isinstance(DETAIL_PAYLOAD["japanese"], list)
    assert isinstance(DETAIL_PAYLOAD["synonyms"], list)
    assert isinstance(SEARCH_PAYLOAD[0]["russian"], str)
    assert isinstance(SEARCH_PAYLOAD[0]["name"], str)
