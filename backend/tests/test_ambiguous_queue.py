"""The ambiguity queue as an administrator meets it: one work, not one card.

The endpoints are called directly, the way the rest of this suite calls them:
what matters here is which rows end up grouped together and what a single
decision does to all of them, neither of which a request round trip shows
better.
"""
import argparse

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api import admin
from app.api.admin import (
    AmbiguousBulkRequest,
    AmbiguousResolutionRequest,
    MergeAndLinkRequest,
    TitleMergeRequest,
    list_ambiguous_mwx,
    merge_duplicates_and_link,
    merge_duplicate_titles,
    resolve_ambiguous_mwx,
    resolve_ambiguous_mwx_group,
)
from app.models.models import (
    Author, Base, LogicalChapter, MwxCatalogCandidate, SourceTitleMapping, Title,
    TitleAuthor, TitleRelation, User,
)
from app.scripts.ambiguous_ops import _assert_one_group, _candidate_ids
from app.services.title_match import group_key_for


async def _session():
    engine = create_async_engine(
        "sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)()


async def _admin(db) -> User:
    admin = User(username="queue-admin", email="queue-admin@example.com",
                 hashed_password="unused", is_admin=True)
    db.add(admin)
    await db.flush()
    return admin


SUMMARY = (
    "Maomao was raised by an apothecary in the pleasure district and is now "
    "sold into the imperial palace as a lowly servant."
)


async def _title(db, name: str, author: str | None = None, **fields) -> Title:
    title = Title(mangadex_id=f"local-{name}-{fields.get('year', '')}", title=name, **fields)
    db.add(title)
    await db.flush()
    if author:
        person = Author(name=author)
        db.add(person)
        await db.flush()
        db.add(TitleAuthor(title_id=title.id, author_id=person.id))
        await db.flush()
    return title


def _card(source_key: str, name: str, matches, scores=None, **snapshot) -> MwxCatalogCandidate:
    body = {"title": name, "alt_titles": [name], "authors": [], **snapshot}
    return MwxCatalogCandidate(
        source_key=source_key, source_title_id=f"{source_key}-{name}", catalog_title=name,
        state="ambiguous", metadata_snapshot=body, match_ids=list(matches),
        match_scores=scores, group_key=group_key_for(body, name),
    )


async def _queue(db, admin, **kwargs):
    return await list_ambiguous_mwx(page=1, limit=25, source=None, current_user=admin, db=db, **kwargs)


def test_ops_candidate_ids_are_strict_and_bounded():
    assert _candidate_ids("3,5") == [3, 5]
    with pytest.raises(argparse.ArgumentTypeError):
        _candidate_ids("3,3")
    with pytest.raises(argparse.ArgumentTypeError):
        _candidate_ids("3;5")


@pytest.mark.asyncio
async def test_ops_mutation_requires_exactly_one_queue_group():
    db = await _session()
    first = await _title(db, "First")
    second = await _title(db, "Second")
    one = _card("mwx-a", "First", [first.id])
    two = _card("mwx-b", "Second", [second.id])
    db.add_all([one, two])
    await db.commit()

    await _assert_one_group(db, [one.id])
    with pytest.raises(ValueError, match="one ambiguous group"):
        await _assert_one_group(db, [one.id, two.id])


@pytest.mark.asyncio
async def test_one_work_carried_by_three_sites_is_one_question():
    db = await _session()
    admin = await _admin(db)
    first, second = await _title(db, "Kusuriya"), await _title(db, "Kusuriya", year=2017)
    db.add_all([
        _card("mwx-a", "Kusuriya no Hitorigoto", [first.id, second.id]),
        _card("mwx-b", "Kusuriya No Hitorigoto!", [second.id]),
        _card("mwx-c", "kusuriya-no-hitorigoto", [first.id]),
    ])
    await db.commit()

    payload = await _queue(db, admin)
    assert payload["total"] == 1 and payload["cards"] == 3
    group = payload["items"][0]
    assert [source["source_key"] for source in group["sources"]] == ["mwx-a", "mwx-b", "mwx-c"]
    # The question is asked about the union of everything any card proposed.
    assert {match["id"] for match in group["matches"]} == {first.id, second.id}


@pytest.mark.asyncio
async def test_matches_are_ordered_by_the_best_score_any_card_gave_them():
    # Two sites carrying one work know different amounts about it. The site
    # that named the author settles which local row is meant, and that answer
    # belongs to the whole group rather than to the card that produced it.
    db = await _session()
    admin = await _admin(db)
    weak, strong = await _title(db, "Hero"), await _title(db, "Hero", author="Oda", year=2020)
    db.add_all([
        _card("mwx-a", "Hero", [weak.id, strong.id]),
        _card("mwx-b", "Hero", [weak.id, strong.id], authors=["Oda"]),
    ])
    await db.commit()

    matches = (await _queue(db, admin))["items"][0]["matches"]
    assert [match["id"] for match in matches] == [strong.id, weak.id]
    assert matches[0]["signals"]["authors"] == "match"
    assert matches[0]["score"] > matches[1]["score"]


@pytest.mark.asyncio
async def test_a_match_carries_what_is_already_attached_to_it():
    # Two works with one name are told apart by what the library already holds
    # and by which sites already deliver them -- neither of which the matcher
    # scores, and both of which decide the case on sight.
    db = await _session()
    admin = await _admin(db)
    full, bare = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    db.add_all([LogicalChapter(title_id=full.id, chapter_number=str(number))
                for number in range(1, 4)])
    db.add(SourceTitleMapping(title_id=full.id, source_key="mwx-a",
                              source_title_id="https://a.example/other", confirmed=True))
    db.add(_card("mwx-a", "Hero", [full.id, bare.id]))
    await db.commit()

    matches = {match["id"]: match for match in (await _queue(db, admin))["items"][0]["matches"]}
    assert matches[full.id]["chapters"] == 3 and matches[bare.id]["chapters"] == 0
    # The card's own source already points that title at another page, so this
    # link cannot be made and the queue says so before it is attempted.
    assert matches[full.id]["mapped_sources"] == {"mwx-a": "https://a.example/other"}
    assert matches[bare.id]["mapped_sources"] == {}


@pytest.mark.asyncio
async def test_a_row_queued_before_the_key_existed_still_stands_alone():
    # Legacy rows carry no group key and no ranking. Collapsing them into one
    # group would hide unrelated works behind each other.
    db = await _session()
    admin = await _admin(db)
    title = await _title(db, "Again")
    other = await _title(db, "Again", year=2011)
    db.add_all([
        MwxCatalogCandidate(source_key="mwx-a", source_title_id="1", catalog_title="Again",
                            state="ambiguous",
                            error=f"multiple exact title matches:{title.id},{other.id}"),
        MwxCatalogCandidate(source_key="mwx-b", source_title_id="2", catalog_title="Blame",
                            state="ambiguous",
                            error=f"multiple exact title matches:{title.id},{other.id}"),
    ])
    await db.commit()

    payload = await _queue(db, admin)
    assert payload["total"] == 2 and payload["cards"] == 2
    # The ids still come out of the error text, so the page is never blank.
    assert {match["id"] for match in payload["items"][0]["matches"]} == {title.id, other.id}
    assert payload["items"][0]["matches"][0]["score"] is None


@pytest.mark.asyncio
async def test_linking_a_group_maps_every_site_to_the_chosen_title():
    db = await _session()
    admin = await _admin(db)
    keep, decoy = await _title(db, "Kusuriya"), await _title(db, "Kusuriya", year=2017)
    cards = [_card("mwx-a", "Kusuriya", [keep.id, decoy.id]),
             _card("mwx-b", "Kusuriya", [keep.id, decoy.id])]
    db.add_all(cards)
    await db.commit()

    result = await resolve_ambiguous_mwx_group(
        AmbiguousBulkRequest(action="link", title_id=keep.id,
                             candidate_ids=[card.id for card in cards]),
        BackgroundTasks(), current_user=admin, db=db)
    assert result["failed"] == [] and len(result["resolved"]) == 2

    mappings = (await db.execute(select(SourceTitleMapping))).scalars().all()
    assert {mapping.source_key for mapping in mappings} == {"mwx-a", "mwx-b"}
    assert {mapping.title_id for mapping in mappings} == {keep.id}
    rows = (await db.execute(select(MwxCatalogCandidate))).scalars().all()
    assert {row.state for row in rows} == {"imported"}
    # The evidence is spent once the question is answered.
    assert all(row.match_ids is None and row.match_scores is None for row in rows)
    assert (await _queue(db, admin))["total"] == 0


@pytest.mark.asyncio
async def test_a_card_that_cannot_be_linked_does_not_undo_the_others():
    db = await _session()
    admin = await _admin(db)
    keep, taken = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    good, clashing = _card("mwx-a", "Hero", [keep.id]), _card("mwx-b", "Hero", [keep.id])
    db.add_all([good, clashing])
    # That very source card is already confirmed as a different local work.
    db.add(SourceTitleMapping(title_id=taken.id, source_key=clashing.source_key,
                              source_title_id=clashing.source_title_id, confirmed=True))
    await db.commit()
    # The refusal rolls the session back, which expires everything loaded.
    good_id, clashing_id, keep_id = good.id, clashing.id, keep.id

    result = await resolve_ambiguous_mwx_group(
        AmbiguousBulkRequest(action="link", title_id=keep_id, candidate_ids=[good_id, clashing_id]),
        BackgroundTasks(), current_user=admin, db=db)
    assert result["resolved"] == [good_id]
    assert [item["source_key"] for item in result["failed"]] == ["mwx-b"]
    assert (await db.get(MwxCatalogCandidate, good_id)).state == "imported"
    assert (await db.get(MwxCatalogCandidate, clashing_id)).state == "ambiguous"


@pytest.mark.asyncio
async def test_skipping_a_group_retires_every_card_in_it():
    db = await _session()
    admin = await _admin(db)
    title = await _title(db, "Hero")
    cards = [_card("mwx-a", "Hero", [title.id]), _card("mwx-b", "Hero", [title.id])]
    db.add_all(cards)
    await db.commit()

    result = await resolve_ambiguous_mwx_group(
        AmbiguousBulkRequest(action="skip", candidate_ids=[card.id for card in cards]),
        BackgroundTasks(), current_user=admin, db=db)
    assert len(result["resolved"]) == 2 and result["title_id"] is None
    rows = (await db.execute(select(MwxCatalogCandidate))).scalars().all()
    assert {row.state for row in rows} == {"skipped"}


@pytest.mark.asyncio
async def test_a_decision_about_cards_that_are_already_answered_is_refused():
    db = await _session()
    admin = await _admin(db)
    title = await _title(db, "Hero")
    card = _card("mwx-a", "Hero", [title.id])
    card.state = "imported"
    db.add(card)
    await db.commit()

    with pytest.raises(HTTPException) as raised:
        await resolve_ambiguous_mwx_group(
            AmbiguousBulkRequest(action="skip", candidate_ids=[card.id]),
            BackgroundTasks(), current_user=admin, db=db)
    assert raised.value.status_code == 404


@pytest.mark.asyncio
async def test_a_verdict_the_catalogue_has_outgrown_is_not_shown():
    # The row was queued when the local title named only its artist, so the
    # card's author read as a conflict. Another source has since supplied the
    # writer. The question is still open, but the reason recorded against it is
    # no longer true, and an administrator must see the catalogue as it is.
    db = await _session()
    admin = await _admin(db)
    theirs = await _title(db, "Our Time", author="Leewol")
    ours = await _title(db, "Our Time", author="Kon Tarou", year=1984)
    db.add(_card("mwx-a", "Our Time", [theirs.id, ours.id], [
        {"title_id": theirs.id, "score": 0.2, "signals": {"name": "weak", "authors": "differ"}},
        {"title_id": ours.id, "score": 0.0, "signals": {"name": "weak", "authors": "differ"}},
    ], authors=["Seaweed Candy"]))
    await db.commit()

    person = Author(name="Seaweed Candy (해초맛사탕)")
    db.add(person)
    await db.flush()
    db.add(TitleAuthor(title_id=theirs.id, author_id=person.id))
    await db.commit()

    matches = (await _queue(db, admin))["items"][0]["matches"]
    assert [match["id"] for match in matches] == [theirs.id, ours.id]
    assert matches[0]["signals"]["authors"] == "match"
    assert matches[0]["score"] > 0.2
    assert matches[1]["signals"]["authors"] == "differ"


@pytest.mark.asyncio
async def test_two_rows_telling_the_same_story_are_named_as_one_work():
    # The queue asks which of two rows the card belongs to. When the two rows
    # are the same manga imported twice there is no answer, and saying so is
    # the only useful thing the page can do.
    db = await _session()
    admin = await _admin(db)
    full = await _title(db, "Hero", author="Oda", description=SUMMARY)
    stub = await _title(db, "Hero", author="Oda", year=2020, description=SUMMARY)
    db.add_all([LogicalChapter(title_id=full.id, chapter_number=str(number))
                for number in range(1, 4)])
    db.add(_card("mwx-a", "Hero", [full.id, stub.id]))
    await db.commit()

    duplicates = (await _queue(db, admin))["items"][0]["duplicates"]
    assert len(duplicates) == 1
    # The row readers are part way through is the one the site keeps.
    assert duplicates[0]["keep"] == full.id and duplicates[0]["drop"] == stub.id
    assert duplicates[0]["signals"]["description"] == "match"


@pytest.mark.asyncio
async def test_a_colouring_is_offered_as_a_copy_and_is_never_the_row_that_stays():
    # The tie the queue can never settle on evidence: a colouring carries the
    # original's name and author, so the card is asked about it forever. Which
    # row survives is not a matter of chapters here -- a merged row keeps its
    # name, and keeping the colouring would leave the catalogue calling the
    # work a copy of itself.
    db = await _session()
    admin = await _admin(db)
    plain = await _title(db, "Hero", author="Oda", description=SUMMARY)
    colour = await _title(db, "Hero (Fan Colored)", author="Oda", year=2020,
                          description="The same pages, in colour, described in other words.")
    db.add_all([LogicalChapter(title_id=colour.id, chapter_number=str(number))
                for number in range(1, 4)])
    db.add(_card("mwx-a", "Hero", [plain.id, colour.id]))
    await db.commit()

    duplicates = (await _queue(db, admin))["items"][0]["duplicates"]
    assert len(duplicates) == 1
    assert duplicates[0]["keep"] == plain.id and duplicates[0]["drop"] == colour.id


@pytest.mark.asyncio
async def test_two_works_that_only_share_a_name_are_not_called_duplicates():
    db = await _session()
    admin = await _admin(db)
    theirs = await _title(db, "Hero", author="Oda", description=SUMMARY)
    ours = await _title(db, "Hero", author="Nakamura", year=2020, description=SUMMARY)
    db.add(_card("mwx-a", "Hero", [theirs.id, ours.id]))
    await db.commit()

    assert (await _queue(db, admin))["items"][0]["duplicates"] == []


@pytest.mark.asyncio
async def test_one_author_writing_two_books_is_not_one_book():
    # An author's whole catalogue shares a name fragment and an author; against
    # the real queue that was enough to propose merging a work into the
    # anthology that reprinted it. Only the summary settles it.
    db = await _session()
    admin = await _admin(db)
    first = await _title(db, "Hero", author="Oda", description=SUMMARY)
    second = await _title(db, "Hero", author="Oda", year=2020,
                          description="A cat detective solves crimes in a seaside town.")
    db.add(_card("mwx-a", "Hero", [first.id, second.id]))
    await db.commit()

    assert (await _queue(db, admin))["items"][0]["duplicates"] == []


@pytest.mark.asyncio
async def test_a_sequel_is_never_offered_as_a_copy_of_what_it_follows():
    # A sequel shares its predecessor's author, its summary and half its name,
    # so it reads like a re-import. The catalogue already knows better, and
    # what it knows outranks what the text looks like.
    db = await _session()
    admin = await _admin(db)
    first = await _title(db, "Hero", author="Oda", description=SUMMARY)
    second = await _title(db, "Hero", author="Oda", year=2020, description=SUMMARY)
    db.add(TitleRelation(title_id=second.id, related_mangadex_id=first.mangadex_id,
                         relation_type="prequel"))
    db.add(_card("mwx-a", "Hero", [first.id, second.id]))
    await db.commit()

    assert (await _queue(db, admin))["items"][0]["duplicates"] == []


@pytest.mark.asyncio
async def test_merging_the_pair_takes_the_question_off_the_page():
    db = await _session()
    admin = await _admin(db)
    keep, drop = await _title(db, "Hero", author="Oda"), await _title(db, "Hero", year=2020)
    card = _card("mwx-a", "Hero", [keep.id, drop.id], [
        {"title_id": drop.id, "score": 0.62, "signals": {"name": "exact"}},
        {"title_id": keep.id, "score": 0.45, "signals": {"name": "exact"}},
    ])
    db.add(card)
    await db.commit()
    card_id = card.id

    report = await merge_duplicate_titles(
        TitleMergeRequest(keep_id=keep.id, drop_id=drop.id), current_user=admin, db=db)
    assert report["kept"] == keep.id and report["queue_settled"] == 1

    # One candidate is not a dispute: the card goes back to the import pass,
    # which is where a mapping actually gets written.
    row = await db.get(MwxCatalogCandidate, card_id)
    assert row.state == "pending" and row.match_ids is None
    assert (await _queue(db, admin))["total"] == 0


@pytest.mark.asyncio
async def test_merge_and_link_is_one_complete_queue_decision():
    db = await _session()
    admin = await _admin(db)
    keep, drop = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    card = _card("mwx-a", "Hero", [keep.id, drop.id])
    db.add(card)
    await db.commit()
    keep_id, drop_id, card_id = keep.id, drop.id, card.id

    report = await merge_duplicates_and_link(
        MergeAndLinkRequest(
            keep_id=keep_id, drop_id=drop_id, candidate_ids=[card_id]),
        background_tasks=BackgroundTasks(), current_user=admin, db=db,
    )

    assert report["kept"] == keep_id and report["resolved"] == [card_id]
    assert await db.get(Title, drop_id) is None
    row = await db.get(MwxCatalogCandidate, card_id)
    assert row.state == "imported" and row.title_id == keep_id
    mapping = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.title_id == keep_id,
        SourceTitleMapping.source_key == "mwx-a",
    ))
    assert mapping is not None and mapping.source_title_id == "mwx-a-Hero"
    assert (await _queue(db, admin))["total"] == 0


@pytest.mark.asyncio
async def test_merge_and_link_rolls_the_merge_back_when_the_source_is_taken():
    db = await _session()
    admin = await _admin(db)
    keep, drop = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    card = _card("mwx-a", "Hero", [keep.id, drop.id])
    db.add_all([card, SourceTitleMapping(
        title_id=keep.id, source_key="mwx-a", source_title_id="another-page")])
    await db.commit()
    keep_id, drop_id, card_id = keep.id, drop.id, card.id

    with pytest.raises(HTTPException) as failure:
        await merge_duplicates_and_link(
            MergeAndLinkRequest(
                keep_id=keep_id, drop_id=drop_id, candidate_ids=[card_id]),
            background_tasks=BackgroundTasks(), current_user=admin, db=db,
        )

    assert failure.value.status_code == 409
    assert await db.get(Title, drop_id) is not None
    row = await db.get(MwxCatalogCandidate, card_id)
    assert row.state == "ambiguous" and row.title_id is None


@pytest.mark.asyncio
async def test_a_card_still_disputing_two_rows_keeps_the_better_score():
    db = await _session()
    admin = await _admin(db)
    keep, drop = await _title(db, "Hero"), await _title(db, "Hero", year=2020)
    rival = await _title(db, "Hero", year=1999)
    db.add(_card("mwx-a", "Hero", [keep.id, drop.id, rival.id], [
        {"title_id": drop.id, "score": 0.62, "signals": {"name": "exact"}},
        {"title_id": rival.id, "score": 0.50, "signals": {"name": "exact"}},
        {"title_id": keep.id, "score": 0.45, "signals": {"name": "exact"}},
    ]))
    await db.commit()

    await merge_duplicate_titles(
        TitleMergeRequest(keep_id=keep.id, drop_id=drop.id), current_user=admin, db=db)

    row = (await db.execute(select(MwxCatalogCandidate))).scalars().first()
    assert row.state == "ambiguous" and row.match_ids == [keep.id, rival.id]
    # The surviving row now holds the metadata that earned the higher score.
    assert {entry["title_id"]: entry["score"] for entry in row.match_scores} == {
        keep.id: 0.62, rival.id: 0.50}


class _MappingOnly:
    """A source that may be attached to a title but may not invent one."""

    key = "nyora-example"
    name = "Example"
    may_create_titles = False


@pytest.mark.asyncio
async def test_creating_a_title_from_a_map_only_source_is_refused_not_crashed(monkeypatch):
    """The administrator is told what to do instead, and nothing is written.

    Such a card reaches the queue like any other, and "создать" is the button
    next to "привязать". Answering it with a 500 from somewhere inside the
    import says only that something went wrong -- not that this source can
    contribute its chapters to a title, just never be the first to name one.
    """
    db = await _session()
    admin_user = await _admin(db)
    title = await _title(db, "Hero")
    card = _card("nyora-example", "Hero", [title.id])
    db.add(card)
    await db.commit()
    monkeypatch.setattr(admin.chapter_provider_registry, "get", lambda key: _MappingOnly())

    with pytest.raises(HTTPException) as raised:
        await resolve_ambiguous_mwx(
            card.id, AmbiguousResolutionRequest(action="create"),
            BackgroundTasks(), current_user=admin_user, db=db)
    assert raised.value.status_code == 422
    assert "привязывать" in raised.value.detail
    # Refused before anything was written, so the card is still a question.
    assert (await db.get(MwxCatalogCandidate, card.id)).state == "ambiguous"
    assert (await db.execute(select(Title))).scalars().all() == [title]


@pytest.mark.asyncio
async def test_a_refused_card_does_not_take_the_rest_of_its_group_down(monkeypatch):
    """One decision covers a group whose sources need not agree about this.

    The bulk route already reports a per-card failure rather than raising, so
    the point being pinned is that the refusal arrives as one -- an
    HTTPException it can catch -- instead of an error that aborts the pass.
    """
    db = await _session()
    admin_user = await _admin(db)
    title = await _title(db, "Hero")
    card = _card("nyora-example", "Hero", [title.id])
    db.add(card)
    await db.commit()
    monkeypatch.setattr(admin.chapter_provider_registry, "get", lambda key: _MappingOnly())

    result = await resolve_ambiguous_mwx_group(
        AmbiguousBulkRequest(action="create", candidate_ids=[card.id]),
        BackgroundTasks(), current_user=admin_user, db=db)
    assert result["resolved"] == []
    assert result["failed"][0]["source_key"] == "nyora-example"


@pytest.mark.asyncio
async def test_creating_from_a_source_that_is_not_connected_is_refused():
    """A key left in the queue after its source was switched off.

    The registry raises LookupError for it, which used to leave the route
    with an unhandled error; the queue outlives configuration, so this is an
    ordinary state, not a bug.
    """
    db = await _session()
    admin_user = await _admin(db)
    title = await _title(db, "Hero")
    card = _card("mwx-retired", "Hero", [title.id])
    db.add(card)
    await db.commit()

    with pytest.raises(HTTPException) as raised:
        await resolve_ambiguous_mwx(
            card.id, AmbiguousResolutionRequest(action="create"),
            BackgroundTasks(), current_user=admin_user, db=db)
    assert raised.value.status_code == 422
    assert "mwx-retired" in raised.value.detail
