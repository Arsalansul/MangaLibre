"""The catalogue read as columns must say exactly what it said as rows.

Three callers match source cards against the catalogue and each used to build
its own copy of this index out of ORM instances. They now share one loader that
reads four columns and a join instead, which on the development catalogue is
291 MB against 1238 MB -- but only if it agrees, on every shape of name the
column actually holds, with the rules in `title_match`.
"""
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from sqlalchemy.pool import StaticPool

from app.models.models import (
    Author, Base, Title, TitleAuthor, TitleNameKey, TitleNameKeyQueue,
)
from app.services.authors import author_keys
from app.services.title_index import (
    load_name_index, matching_titles, reconcile_name_keys, remember_names,
    titles_named,
)
from app.services.title_match import match_local_titles, name_snapshot, title_names


async def _factory():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _populate(db):
    """One row of every shape the three name columns are known to hold."""
    rows = [
        # The ordinary case, plus the same name repeated across columns: one
        # key, one reference, not three.
        Title(mangadex_id="local:1", title="Kaiju No. 8",
              localized_titles={"ru": "Кайдзю №8", "en": "Kaiju No. 8"},
              alt_titles=["Kaiju No. 8", "怪獣8号"]),
        # MangaDex writes alt_titles as a list of one-key dictionaries.
        Title(mangadex_id="local:2", title="Vinland Saga", localized_titles=None,
              alt_titles=[{"ja": "ヴィンランド・サガ"}, {"ru": "Сага о Винланде"}]),
        # A parser that answered with something other than text, and a name
        # that normalises to nothing at all.
        Title(mangadex_id="local:3", title="Berserk", localized_titles={"ru": None},
              alt_titles=[42, None, "   ", "!!!", "Берсерк"]),
        # Two works genuinely sharing a name: the index is a set of ids per key
        # and this is the case that makes the queue ask an administrator.
        Title(mangadex_id="local:4", title="Bleach", alt_titles=[]),
        Title(mangadex_id="local:5", title="BLEACH", alt_titles=None),
        # Nothing but a title, and no author at all.
        Title(mangadex_id="local:6", title="Уединённый", localized_titles={}),
    ]
    db.add_all(rows)
    await db.flush()
    author = Author(name="Naoya Matsumoto", role="story")
    other = Author(name="Makoto Yukimura", role="story")
    db.add_all([author, other])
    await db.flush()
    db.add_all([
        TitleAuthor(title_id=rows[0].id, author_id=author.id),
        TitleAuthor(title_id=rows[1].id, author_id=other.id),
        # One title, two authors: the keys of both belong to it.
        TitleAuthor(title_id=rows[1].id, author_id=author.id),
    ])
    await db.commit()
    return rows


async def _from_orm(db):
    titles = (await db.execute(
        select(Title).options(selectinload(Title.authors))
    )).scalars().all()
    names: dict[str, set[int]] = {}
    for title in titles:
        for name in title_names(title):
            names.setdefault(name, set()).add(title.id)
    authors = {title.id: author_keys(author.name for author in title.authors)
               for title in titles}
    return names, {title_id: keys for title_id, keys in authors.items() if keys}


@pytest.mark.asyncio
async def test_the_streamed_index_is_the_one_the_rows_would_have_built():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            await _populate(db)

            streamed = await load_name_index(db)

            assert streamed == await _from_orm(db)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_name_two_works_share_keeps_both_of_them():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)

            names, _ = await load_name_index(db)

        # Differing only in case, so `normalized_name` folds them together --
        # which is the whole reason the ambiguity queue exists.
        assert names["bleach"] == {rows[3].id, rows[4].id}
        assert names["kaijuno8"] == {rows[0].id}
        # Punctuation and whitespace are not names, and neither is an integer
        # a parser left in the column.
        assert "" not in names
        assert names["берсерк"] == {rows[2].id}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_title_with_no_author_is_absent_rather_than_empty():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)

            _, authors = await load_name_index(db)

        # `match_local_titles` reads this with `.get(id, set())`, so absent and
        # empty mean the same thing to it -- and on the real catalogue that is
        # thirty-eight thousand empty sets nobody looks at.
        assert rows[5].id not in authors
        assert author_keys(["Naoya Matsumoto"]) <= authors[rows[0].id]
        # Both authors of one work, not whichever row the join returned last.
        assert authors[rows[1].id] == author_keys(["Makoto Yukimura", "Naoya Matsumoto"])
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_empty_catalogue_is_two_empty_indexes():
    engine, factory = await _factory()
    try:
        async with factory() as db:
            assert await load_name_index(db) == ({}, {})
            # And the session is still usable: a stream left half-read would
            # hold the connection and fail here instead.
            await db.commit()
    finally:
        await engine.dispose()


def _card(title, *names, authors=()):
    """A source card in the shape the matcher reads one in."""
    return {"title": title, "alt_titles": [title, *names], "authors": list(authors)}


@pytest.mark.asyncio
async def test_the_stored_keys_answer_what_the_whole_catalogue_answered():
    """The table replaces the index, so it has to give the same answers.

    Every shape in the fixture at once, against the function the callers used
    to reach the same verdict with: a name two works share, a name only an
    author separates, a name in another alphabet, and a name nothing has.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)
            names, authors = await load_name_index(db)
            await reconcile_name_keys(db)

            for card in (
                _card("Kaiju No. 8"),
                _card("Кайдзю №8"),
                _card("Bleach"),
                _card("Bleach", authors=["Naoya Matsumoto"]),
                _card("Vinland Saga", "ヴィンランド・サガ"),
                _card("Берсерк"),
                _card("A Work Nobody Has"),
            ):
                assert await matching_titles(db, card) == match_local_titles(
                    card, names, authors), card["title"]
            assert await matching_titles(db, _card("Bleach")) == {
                rows[3].id, rows[4].id}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_bare_name_is_matched_by_the_catalogue_s_own_rules():
    """A script holding nothing but a name still gets the catalogue's answer.

    `name_snapshot` is what the two Nyora scripts reach for now, having each
    carried a `normalize_title` of their own that casefolded, collapsed
    whitespace and stopped -- so a listing spelling a work "Kaiju No.8" was a
    work the catalogue did not have. The three answers that differ from that
    one are all here: punctuation is not part of a name, a name two works share
    is two answers rather than the first of them, and a name that is only
    punctuation is not a name.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)
            await reconcile_name_keys(db, full=True)

            assert await matching_titles(db, name_snapshot("Kaiju No.8")) == {
                rows[0].id}
            assert await matching_titles(db, name_snapshot("Bleach")) == {
                rows[3].id, rows[4].id}
            assert await matching_titles(db, name_snapshot("!!!")) == set()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_name_a_title_lost_stops_finding_it():
    """The keys are a copy, and a copy that is never withdrawn is a wrong answer.

    A title renamed by a merge or by a re-import keeps its old row in the table
    until something takes it out, and until then a card bearing the old name is
    matched onto a title that no longer answers to it.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)
            await reconcile_name_keys(db)
            assert await titles_named(db, ["берсерк"]) == {"берсерк": {rows[2].id}}

            rows[2].alt_titles = ["Guts"]
            await db.commit()
            # `full` explicitly: on PostgreSQL the trigger has queued this row
            # and the drain would find it, but SQLite carries no trigger and
            # the automatic choice reflects that.
            await reconcile_name_keys(db, full=True)

            assert await titles_named(db, ["берсерк"]) == {}
            assert await titles_named(db, ["guts"]) == {"guts": {rows[2].id}}
            # The name it kept is still its own.
            assert await titles_named(db, ["berserk"]) == {"berserk": {rows[2].id}}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_key_left_over_from_before_a_rename_matches_nothing():
    """Between two drains the table is a guess, and a guess may not decide.

    The keys are only as fresh as the last pass, and the pass that drains them
    is the one `PAUSE_BACKGROUND_SYNC` turns off -- while the import button
    behind `import_mwx_title` goes on matching against them all day. So the
    stale key is left in place here deliberately: what it proposes must be put
    to the rows before it is believed.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)
            await reconcile_name_keys(db)

            rows[2].alt_titles = ["Guts"]
            await db.commit()
            # No reconcile: this is the window the guard exists for.
            assert await titles_named(db, ["берсерк"]) == {"берсерк": {rows[2].id}}

            assert await matching_titles(db, _card("Берсерк")) == set()
            # The title is still itself, by a name it did not lose.
            assert await matching_titles(db, _card("Berserk")) == {rows[2].id}
            # And the name it gained is simply not found yet, which is the one
            # way the table is allowed to be wrong: a miss, never a mismatch.
            assert await matching_titles(db, _card("Guts")) == set()
            await reconcile_name_keys(db, full=True)
            assert await matching_titles(db, _card("Guts")) == {rows[2].id}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_drain_rewrites_the_queued_titles_and_leaves_the_rest_alone():
    """What a pass does on PostgreSQL, where the trigger names what changed.

    The queue is the whole economy of the thing: rewriting 414426 rows every
    twenty minutes to catch the four titles that were edited is what the table
    was supposed to avoid.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)
            await reconcile_name_keys(db)

            rows[0].alt_titles = ["Kaiju No. 8", "Monster #8"]
            rows[5].title = "Renamed Behind The Queue"
            # Only the first is announced, standing in for the trigger.
            db.add(TitleNameKeyQueue(title_id=rows[0].id))
            await db.commit()

            written = await reconcile_name_keys(db, full=False)

            assert written == len(title_names(rows[0]))
            assert await titles_named(db, ["monster8"]) == {"monster8": {rows[0].id}}
            # Still findable by the names it kept, not replaced by the new one.
            assert await titles_named(db, ["kaijuno8"]) == {"kaijuno8": {rows[0].id}}
            # Nobody said this one changed, so nobody looked, and its old key
            # stands -- which is the trigger's job to prevent, not the drain's.
            assert await titles_named(db, ["уединённый"]) == {"уединённый": {rows[5].id}}
            assert (await db.execute(select(TitleNameKeyQueue.title_id))).scalars().all() == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_title_answers_to_its_names_before_its_transaction_commits():
    """A pass that creates a title must be able to find it again immediately.

    Two sources describing one new work are applied one after the other inside
    the same run, and the second only finds the first's work because the keys
    were written where it can read them.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            await _populate(db)
            await reconcile_name_keys(db)

            fresh = Title(mangadex_id="local:new", title="Sakamoto Days",
                          alt_titles=["サカモトデイズ"])
            db.add(fresh)
            await db.flush()
            await remember_names(db, fresh)

            assert await matching_titles(db, _card("サカモトデイズ")) == {fresh.id}

            await db.rollback()
            # And it takes its keys with it, so a candidate that fails after
            # creating a title does not leave the name pointing at nothing.
            assert await titles_named(db, ["sakamotodays", "サカモトデイズ"]) == {}
    finally:
        await engine.dispose()


class _LockedOut:
    """A session that says it is PostgreSQL and that the lock is already taken.

    The real race needs two processes and a real advisory lock, which no test
    here can have. What can be pinned is the half that is ours: that a drain
    which fails to claim writes nothing at all.
    """

    def __init__(self):
        self.bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    async def scalar(self, statement):
        return False

    async def execute(self, statement, *args):
        raise AssertionError("a drain that lost the claim must not write")

    async def stream(self, statement):
        raise AssertionError("a drain that lost the claim must not read the catalogue")

    async def commit(self):
        raise AssertionError("a drain that lost the claim has nothing to commit")


@pytest.mark.asyncio
async def test_a_drain_that_finds_another_one_running_leaves_the_queue_alone():
    """Two drains over overlapping ids is a deadlock, or worse.

    `enrich_mwx_metadata`, the scheduled job and `sync_mwx_catalog` in a shell
    all start one, in as many processes. The expensive case is a rebuild racing
    an incremental drain: the loser deletes rows the winner has not inserted
    yet and then inserts them itself, on a primary key that now has them twice.

    The loser also has to stop before `load_name_index`, not after -- which is
    why reading the catalogue is an assertion here and not just the writes.
    """
    assert await reconcile_name_keys(_LockedOut(), full=True) == 0


@pytest.mark.asyncio
async def test_a_drain_rewrites_at_most_its_budget_and_leaves_the_rest_queued():
    """A caller with a deadline must be able to say how much of it to spend.

    `enrich_mwx_metadata` drains the queue before it starts, inside its own
    twenty-five minutes. Unbounded, a long queue makes that a livelock: the
    pass never reaches a candidate, times out, and starts the same drain again.
    Bounded, it answers for what it can and the scheduled drain owns the rest.

    Lowest ids first, which is the part that makes the queue a queue: with a
    limit and no order the same note can miss the cut forever.
    """
    engine, factory = await _factory()
    try:
        async with factory() as db:
            rows = await _populate(db)
            await reconcile_name_keys(db)

            for row in rows[:4]:
                row.title = f"Renamed {row.id}"
                db.add(TitleNameKeyQueue(title_id=row.id))
            await db.commit()

            # `full` spelled out: on SQLite the automatic choice is a rebuild,
            # which ignores the budget by design.
            written = await reconcile_name_keys(db, full=False, budget=2)

            # The budget counts titles; the return value counts keys, and a
            # title has as many as it has names.
            assert written == len(title_names(rows[0])) + len(title_names(rows[1]))
            assert await titles_named(db, [f"renamed{rows[0].id}"]) == {
                f"renamed{rows[0].id}": {rows[0].id}}
            assert await titles_named(db, [f"renamed{rows[1].id}"]) == {
                f"renamed{rows[1].id}": {rows[1].id}}
            # Still answering to the name it no longer has, because nobody got
            # to it -- the staleness the budget trades for the deadline.
            assert await titles_named(db, [f"renamed{rows[2].id}"]) == {}
            assert (await db.execute(
                select(TitleNameKeyQueue.title_id).order_by(TitleNameKeyQueue.title_id)
            )).scalars().all() == [rows[2].id, rows[3].id]
    finally:
        await engine.dispose()
