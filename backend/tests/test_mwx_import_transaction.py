"""When the import button lets go of its database connection.

`import_mwx_title` asks the database whether this source title is already
mapped, and then -- on the answer "no" -- goes out to the source's website for
its metadata, which `api/search.py` allows forty-five seconds. The lookup
checks a pooled connection out and opens a read transaction, and a session
holds that connection until the transaction ends. So the whole fetch used to
be spent occupying one of the thirty request-pool slots, which is the defect
64ef240 took out of the two reader routes, reaching the pool through the
import button instead.

What is pinned here is the release itself, and the reason it is a rollback and
not a commit: the administrator's caller has an uncommitted `match_ids = None`
pending on the candidate row when it calls in, and that list is the collision
the ambiguity queue is built from. Committing it would publish the erasure on
an import that then fails, leaving a card nobody can resolve because the
titles it collided with are no longer recorded anywhere.

Routes are called directly, as the rest of this suite calls them.
"""
import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import admin, search
from app.api.admin import AmbiguousResolutionRequest, resolve_ambiguous_mwx
from app.api.search import ExternalImportRequest, import_external_title
from app.models.models import Base, MwxCatalogCandidate, SourceTitleMapping, Title, User
from app.services.chapter_providers.mwx import MwxChapterProvider
from app.services.mwx_catalog import import_mwx_title
from app.services.title_match import group_key_for

SPEC = {"parser": "yagami", "name": "Yagami", "language": "ru", "html_hosts": ["read.yagami.me"],
        "image_hosts": ["read.yagami.me"], "cover_hosts": ["read.yagami.me"], "enabled": True}
LINK = "https://read.yagami.me/manga/hero"


async def _session():
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)()


async def _admin(db) -> User:
    user = User(username="import-admin", email="import-admin@example.com",
                hashed_password="unused", is_admin=True)
    db.add(user)
    await db.flush()
    return user


def _card(matches) -> MwxCatalogCandidate:
    body = {"title": "Hero", "alt_titles": ["Hero"], "authors": []}
    return MwxCatalogCandidate(
        source_key="mwx-yagami", source_title_id=LINK, catalog_title="Hero",
        state="ambiguous", metadata_snapshot=body, match_ids=list(matches),
        match_scores=[{"title_id": matches[0], "score": 0.61}],
        group_key=group_key_for(body, "Hero"),
    )


def _provider(monkeypatch, get_metadata):
    """A real provider -- `is_mwx` is an isinstance check -- with only its one
    outbound call replaced. The registry is a singleton, so patching it here
    is what `mwx_catalog` sees too."""
    provider = MwxChapterProvider(SPEC)
    monkeypatch.setattr(provider, "get_metadata", get_metadata)
    monkeypatch.setattr(admin.chapter_provider_registry, "get", lambda key: provider)
    return provider


def _metadata() -> dict:
    return {"title": "Hero", "link": LINK, "alt_titles": [], "genres": [],
            "author": "", "summary": "", "cover": None, "status": None}


@pytest.mark.asyncio
async def test_the_database_is_released_before_the_source_is_asked(monkeypatch):
    """The whole point of the change, stated as a test.

    `in_transaction()` rather than a count of open sessions, because the
    session here belongs to the caller and stays open either way -- what must
    not still be true while the source is being read is that it holds a
    connection. Deleting the rollback makes this list read [True].
    """
    db = await _session()
    held = []

    async def get_metadata(source_title_id, include_chapters=False):
        held.append(db.in_transaction())
        return _metadata()

    _provider(monkeypatch, get_metadata)
    title = await import_mwx_title(
        db, source_key="mwx-yagami", source_title_id=LINK, searched_title="Hero")

    assert held == [False]
    # And the write that follows still happened, in a transaction of its own.
    assert title.id is not None
    mapping = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.source_title_id == LINK))
    assert mapping.title_id == title.id


@pytest.mark.asyncio
async def test_a_title_this_source_already_carries_is_not_fetched_again(monkeypatch):
    """The fast path answers from the mapping, so it never reaches the source
    -- and therefore never reaches the rollback either."""
    db = await _session()
    existing = Title(mangadex_id="local-hero", title="Hero", alt_titles=["Hero"])
    db.add(existing)
    await db.flush()
    db.add(SourceTitleMapping(title_id=existing.id, source_key="mwx-yagami",
                              source_title_id=LINK, confirmed=True))
    await db.commit()

    async def get_metadata(source_title_id, include_chapters=False):
        raise AssertionError("a mapped title must not be fetched again")

    _provider(monkeypatch, get_metadata)
    title = await import_mwx_title(
        db, source_key="mwx-yagami", source_title_id=LINK, searched_title="Hero")
    assert title.id == existing.id


@pytest.mark.asyncio
async def test_resolving_a_card_as_create_still_clears_its_collision_list(monkeypatch):
    """The rollback lands in the middle of the administrator's own write.

    `_apply_resolution` sets `match_ids = None` before calling the import and
    re-applies it afterwards on a re-fetched row; this is the check that the
    re-fetch is doing its job, because the rollback in between now throws the
    first assignment away.
    """
    db = await _session()
    admin_user = await _admin(db)
    rival = Title(mangadex_id="local-rival", title="Hero", alt_titles=["Hero"])
    db.add(rival)
    await db.flush()
    card = _card([rival.id])
    db.add(card)
    await db.commit()
    # Read before the call: the rollback inside the import expires every
    # loaded row, and reaching for an identifier afterwards would be a lazy
    # load rather than the assertion this test means to make.
    card_id, rival_id = card.id, rival.id

    async def get_metadata(source_title_id, include_chapters=False):
        return _metadata()

    _provider(monkeypatch, get_metadata)
    result = await resolve_ambiguous_mwx(
        card_id, AmbiguousResolutionRequest(action="create"),
        BackgroundTasks(), current_user=admin_user, db=db)

    assert result["state"] == "imported" and result["title_id"]
    row = await db.get(MwxCatalogCandidate, card_id)
    assert row.state == "imported" and row.title_id == result["title_id"]
    assert row.match_ids is None and row.match_scores is None


@pytest.mark.asyncio
async def test_an_import_that_fails_leaves_the_collision_list_intact(monkeypatch):
    """This is the test that rejects `commit()` in place of `rollback()`.

    A commit before the fetch would publish the `match_ids = None` that
    `_apply_resolution` has pending, and the failure below would then leave a
    card still marked ambiguous with nothing recorded about what it was
    ambiguous with -- the queue groups and ranks from exactly those ids
    (api/admin.py:_candidate_match_ids), so the administrator would be asked a
    question whose options had been deleted.
    """
    db = await _session()
    admin_user = await _admin(db)
    rival = Title(mangadex_id="local-rival", title="Hero", alt_titles=["Hero"])
    db.add(rival)
    await db.flush()
    card = _card([rival.id])
    db.add(card)
    await db.commit()
    # Read before the call: the rollback inside the import expires every
    # loaded row, and reaching for an identifier afterwards would be a lazy
    # load rather than the assertion this test means to make.
    card_id, rival_id = card.id, rival.id

    async def get_metadata(source_title_id, include_chapters=False):
        raise ValueError("источник ответил мусором")

    _provider(monkeypatch, get_metadata)
    with pytest.raises(HTTPException) as raised:
        await resolve_ambiguous_mwx(
            card_id, AmbiguousResolutionRequest(action="create"),
            BackgroundTasks(), current_user=admin_user, db=db)
    assert raised.value.status_code == 422

    row = await db.get(MwxCatalogCandidate, card_id)
    assert row.state == "ambiguous"
    assert row.match_ids == [rival_id]
    assert row.match_scores == [{"title_id": rival_id, "score": 0.61}]


@pytest.mark.asyncio
async def test_the_mangadex_import_holds_no_connection_while_it_waits(monkeypatch):
    """The other branch of the same route, which needs no rollback.

    It takes no authenticating dependency and queries nothing before the
    fetch, so the session has emitted no statement and holds no connection.
    That is a property of the code above the fetch rather than of anything
    written there, which is why it is worth a test: a lookup added at the top
    of the handler would put a connection back across twelve seconds of
    MangaDex without changing a single line that looks like it did.
    """
    db = await _session()
    held = []

    async def get_manga_detail(source_id):
        held.append(db.in_transaction())
        return {"data": {"id": source_id}}

    class _Sync:
        def __init__(self, session):
            self._db = session

        async def sync_manga(self, data):
            title = Title(mangadex_id=data["id"], title="Hero", alt_titles=[])
            self._db.add(title)
            await self._db.flush()
            return title

    monkeypatch.setattr(search.mangadex_service, "get_manga_detail", get_manga_detail)
    monkeypatch.setattr(search, "SyncService", _Sync)
    answer = await import_external_title(
        ExternalImportRequest(source="mangadex", source_id="md-hero", title="Hero"), db=db)

    assert held == [False]
    assert answer["title_id"]
