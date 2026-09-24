"""Where the matching rules are looked up, as opposed to where they are written.

`title_match` holds the rules -- what counts as the same name, which names are
too weak to stand alone, how two candidates are scored against each other -- and
has no database in it. This module is how the catalogue is read so those rules
can be applied to it, and nothing here decides anything.

The split matters because three callers need the same two indexes and each had
grown its own copy: the metadata pass, the single-title import behind the
reader's "import this result" button, and the ambiguity backfill. A fourth
spelling of the same loop is how they stop agreeing.
"""
from __future__ import annotations

from sqlalchemy import delete, func, insert, select

from app.models.models import (
    Author, Title, TitleAuthor, TitleNameKey, TitleNameKeyQueue,
)
from app.services.authors import author_keys
from app.services.title_match import (
    name_matches, names_from, narrow_by_author, snapshot_keys, title_names,
)

# Rows per round trip while streaming. Large enough that the catalogue is not
# read in ten thousand conversations, small enough that a chunk is not the
# memory the streaming was for.
INDEX_CHUNK = 5000


async def load_name_index(db) -> tuple[dict[str, set[int]], dict[int, set[str]]]:
    """Every name and every author in the catalogue, keyed the way matching asks.

    Columns rather than ORM rows, and this is the whole point of the function.
    Measured against 166241 titles on the development database, the same two
    indexes built from `select(Title)` cost 1238 MB and this costs 291 MB, for
    byte-identical results -- an ORM row carries an identity map entry, an
    attribute state dictionary and a place in the session for every column the
    index never reads.

    It also means the result is strings and integers. Nothing in it can be
    expired by a rollback, so a caller that fails a unit of work and rolls it
    back keeps the index it already has instead of reading the catalogue again.

    Streamed, so the rows are not first assembled into one list the size of the
    catalogue. Both statements are consumed before returning: a live server-side
    cursor holds the session's connection, and the callers commit.

    Titles with no author are absent from the second index rather than present
    with an empty set -- `match_local_titles` reads it with `.get(id, set())`,
    and 38000 empty sets are 38000 objects to no purpose.
    """
    names: dict[str, set[int]] = {}
    rows = await db.stream(
        select(Title.id, Title.title, Title.localized_titles, Title.alt_titles)
        .execution_options(yield_per=INDEX_CHUNK)
    )
    async for title_id, title, localized_titles, alt_titles in rows:
        for key in names_from(title, localized_titles, alt_titles):
            names.setdefault(key, set()).add(title_id)

    by_title: dict[int, list[str]] = {}
    rows = await db.stream(
        select(TitleAuthor.title_id, Author.name)
        .join(Author, Author.id == TitleAuthor.author_id)
        .execution_options(yield_per=INDEX_CHUNK)
    )
    async for title_id, name in rows:
        by_title.setdefault(title_id, []).append(name)
    return names, {title_id: author_keys(found) for title_id, found in by_title.items()}


# What `normalized_name` produced when the stored keys were written. Bump it
# whenever that function changes, and `init_db` empties the table so the next
# pass writes the keys the new rule gives -- the same trick `search_text` plays
# with its `IS DISTINCT FROM` refill, except that the expression cannot be
# compared from SQL here, so the version stands in for the comparison.
NAME_KEY_VERSION = "1"

# Rows per INSERT while rebuilding. The catalogue is 414426 of them; one
# statement would be one enormous parameter list, and one statement per row
# would be 414426 round trips.
WRITE_CHUNK = 5000


def _chunks(values: list, size: int = WRITE_CHUNK):
    for start in range(0, len(values), size):
        yield values[start:start + size]


# The key for the advisory lock below. Any 64-bit number will do and this one
# means nothing; what matters is that it is the only one. Nothing else in the
# codebase takes an advisory lock, so a second one has to be given a different
# number here, where both can be seen at once.
NAME_KEY_DRAIN_LOCK = 4_815_162_342_000_001


async def _claim_the_drain(db) -> bool:
    """Whether this transaction may rewrite the keys, or somebody else is.

    Three paths start a drain -- `enrich_mwx_metadata`, the scheduled job and
    `sync_mwx_catalog` run by hand -- in as many processes. Two of them at once
    means `DELETE ... WHERE title_id IN (...)` racing an `INSERT` over
    overlapping ids: a deadlock in the ordinary case, and a primary key
    violation when one of them is a full rebuild, because the loser's `DELETE`
    ran before the winner's rows existed and its `INSERT` runs after.

    An advisory lock and not a Redis one, although the three jobs beside this
    one use Redis: a Redis lock hangs on a scheduled job, and would not cover
    `enrich_mwx_metadata` or a script somebody ran in a shell. The database is
    the only thing all three paths have in common. `xact` because both branches
    below commit exactly once at the end, so the lock is dropped by that commit
    and there is no `finally` to forget.

    `try` rather than blocking, because "somebody else is already draining" is
    a complete answer and not an error. Blocking would have
    `enrich_mwx_metadata` spend its deadline waiting for a 414426-row rebuild.

    Taken before `load_name_index`, deliberately: a loser that waited until
    after it would have spent 291 MB to find out it was not needed.
    """
    if db.bind.dialect.name != "postgresql":
        # No advisory locks, and nothing to protect against either: the test
        # database has one session in one process.
        return True
    return bool(await db.scalar(
        select(func.pg_try_advisory_xact_lock(NAME_KEY_DRAIN_LOCK))))


async def reconcile_name_keys(db, *, full: bool | None = None,
                              budget: int | None = None) -> int:
    """Bring `title_name_keys` up to what the name columns currently say.

    Ordinarily this drains `title_name_key_queue`, which a trigger fills with
    the id of every title whose names were written. `full` rebuilds the lot
    instead, and is chosen automatically when the table is empty and the
    catalogue is not: that covers the first run after deployment, a version
    bump, and every SQLite test database, where no trigger exists at all.

    The queue is read before it is cleared rather than claimed with a
    `RETURNING` delete, so a crash halfway leaves the work to be done again
    instead of dropping it. The cost is a narrow race -- a title rewritten
    between the read of its columns and the delete of its note loses that
    note -- which only one scheduled job can lose against, and which the next
    edit of that title repairs.

    Both branches commit exactly once, at the end, and that is what releases
    the lock `_claim_the_drain` took. Committing each chunk instead -- which a
    budget makes tempting -- would quietly let a second drain in halfway
    through this one.

    `budget` caps how many queued titles one call answers for, so that a caller
    with a deadline of its own cannot be made to spend all of it here. A full
    rebuild ignores it: half a rebuilt key table is not a state the catalogue
    can be left in, and the caller that asked for one wants the whole thing or
    nothing.
    """
    if full is None:
        if db.bind.dialect.name != "postgresql":
            # No trigger, so no queue, so no way to know which titles changed:
            # the only reconcile that can be right is the whole thing. This is
            # the test database, where a catalogue is a dozen rows.
            full = True
        else:
            has_keys = await db.scalar(select(TitleNameKey.title_id).limit(1))
            has_titles = await db.scalar(select(Title.id).limit(1))
            full = has_titles is not None and has_keys is None
    if full:
        if not await _claim_the_drain(db):
            return 0
        names, _ = await load_name_index(db)
        await db.execute(delete(TitleNameKey))
        await db.execute(delete(TitleNameKeyQueue))
        rows = [{"title_id": title_id, "name_key": key}
                for key, title_ids in names.items() for title_id in title_ids]
        for chunk in _chunks(rows):
            await db.execute(insert(TitleNameKey), chunk)
        await db.commit()
        return len(rows)

    # Ordered, and the order is not decoration: with a `LIMIT` and no `ORDER
    # BY` the rows a call sees are whatever the plan hands back, and an id can
    # miss the cut any number of passes in a row. Ascending by id makes the
    # queue a queue -- every note reaches the head after a bounded number of
    # drains, because the ones ahead of it are deleted as they are answered.
    queued = (await db.execute(
        select(TitleNameKeyQueue.title_id)
        .order_by(TitleNameKeyQueue.title_id)
        .limit(budget)
    )).scalars().all()
    if not queued:
        return 0
    # Claimed after the queue is read rather than before, so that the ordinary
    # tick -- an empty queue, which is most of them -- never takes a lock it
    # would then hold until its caller's next commit. The list can be stale by
    # the time the lock is granted; rewriting a key to the value it already has
    # and deleting a note already deleted both cost nothing.
    if not await _claim_the_drain(db):
        return 0
    written = 0
    for chunk in _chunks(queued):
        await db.execute(delete(TitleNameKey).where(TitleNameKey.title_id.in_(chunk)))
        rows = [
            {"title_id": title_id, "name_key": key}
            for title_id, title, localized_titles, alt_titles in (await db.execute(
                select(Title.id, Title.title, Title.localized_titles, Title.alt_titles)
                .where(Title.id.in_(chunk))
            ))
            for key in names_from(title, localized_titles, alt_titles)
        ]
        if rows:
            await db.execute(insert(TitleNameKey), rows)
        # Ids the catalogue no longer has are dropped here too: the keys went
        # with the title through `ON DELETE CASCADE`, and the note is all that
        # was left of it.
        await db.execute(delete(TitleNameKeyQueue).where(TitleNameKeyQueue.title_id.in_(chunk)))
        written += len(rows)
    await db.commit()
    return written


# How many keys or ids one lookup asks about. A wave of the catalogue pass has
# a dozen cards and perhaps a hundred names between them, so this is a ceiling
# rather than a working size -- but `IN` is a bound parameter each, and
# PostgreSQL stops at 65535 of them.
READ_CHUNK = 5000


async def titles_named(db, keys) -> dict[str, set[int]]:
    """Which titles answer to each of these names, from the stored keys.

    The reason the table exists. The same question used to be answered by
    reading all three name columns of all 166241 titles and folding them in
    Python, which is a minute -- longer than the deadline on the request that
    asks it. Here it is an index lookup.

    A key nothing answers to is absent rather than present and empty, because
    `name_matches` reads it with `.get(key, set())` and most of a card's names
    match nothing.
    """
    keys = sorted(set(keys))
    found: dict[str, set[int]] = {}
    for chunk in _chunks(keys, READ_CHUNK):
        for name_key, title_id in await db.execute(
            select(TitleNameKey.name_key, TitleNameKey.title_id)
            .where(TitleNameKey.name_key.in_(chunk))
        ):
            found.setdefault(name_key, set()).add(title_id)
    return found


async def author_keys_for(db, title_ids) -> dict[int, set[str]]:
    """The author keys of these titles alone, for narrowing a set of matches.

    Asked only of the titles a name already proposed, which is two or three of
    them -- the whole author index is 128307 entries and is read here to
    compare against four.
    """
    by_title: dict[int, list[str]] = {}
    for chunk in _chunks(sorted(set(title_ids)), READ_CHUNK):
        for title_id, name in await db.execute(
            select(TitleAuthor.title_id, Author.name)
            .join(Author, Author.id == TitleAuthor.author_id)
            .where(TitleAuthor.title_id.in_(chunk))
        ):
            by_title.setdefault(title_id, []).append(name)
    return {title_id: author_keys(found) for title_id, found in by_title.items()}


async def matching_titles(db, snapshot: dict) -> set[int]:
    """The local titles one source card could be, asked of the database.

    Two or three indexed lookups where the callers used to build two whole
    indexes, and the last is skipped unless the others left a question: a card
    matching one title or none has nothing for an author to narrow.

    The table proposes and the rows confirm. A stored key is a copy of what a
    name column said at the last drain, and a copy can be stale in two ways:
    a title gained a name, or it lost one. A gained name is a match this misses
    and the next pass finds. A lost name is a match onto a title that no longer
    answers to it -- a wrong answer, written into a mapping, undone by hand.
    Asking the two or three proposed rows what they are called now costs one
    small query and leaves only the harmless failure.
    """
    keys = snapshot_keys(snapshot)
    proposed = name_matches(snapshot, await titles_named(db, keys))
    if not proposed:
        return proposed
    matches = name_matches(snapshot, await names_of(db, proposed, keys))
    if len(matches) < 2:
        return matches
    return narrow_by_author(snapshot, matches, await author_keys_for(db, matches))


async def names_of(db, title_ids, keys) -> dict[str, set[int]]:
    """What these titles are called now, as an index over the names asked about.

    The same shape `titles_named` returns, so that the weak-name rules in
    `name_matches` apply to the confirmation exactly as they applied to the
    proposal -- narrowed to `keys` because a title's other forty names cannot
    decide anything about a card that did not mention them.
    """
    live: dict[str, set[int]] = {}
    for chunk in _chunks(sorted(set(title_ids)), READ_CHUNK):
        for title_id, title, localized, alternatives in await db.execute(
            select(Title.id, Title.title, Title.localized_titles, Title.alt_titles)
            .where(Title.id.in_(chunk))
        ):
            for key in names_from(title, localized, alternatives) & keys:
                live.setdefault(key, set()).add(title_id)
    return live


async def remember_names(db, title) -> None:
    """Record this title's names now, without waiting for the next pass.

    The trigger has already queued the row, and draining that queue is what
    would ordinarily write these. But a pass that creates a title has to be
    able to find it again a moment later -- two sources describing one work in
    one run is exactly how the catalogue acquires a duplicate -- and the queue
    is not drained until the next pass.

    Written in the caller's transaction on purpose. A creation that then rolls
    back takes its keys with it, which is what makes this safe to do before the
    work the candidate might still fail at.
    """
    await db.execute(delete(TitleNameKey).where(TitleNameKey.title_id == title.id))
    rows = [{"title_id": title.id, "name_key": key} for key in title_names(title)]
    if rows:
        await db.execute(insert(TitleNameKey), rows)
    # The note the trigger just left is answered, and leaving it would have the
    # next pass rewrite these same rows to the same values.
    await db.execute(
        delete(TitleNameKeyQueue).where(TitleNameKeyQueue.title_id == title.id))
