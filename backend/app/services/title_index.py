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

from sqlalchemy import delete, insert, select

from app.models.models import (
    Author, Title, TitleAuthor, TitleNameKey, TitleNameKeyQueue,
)
from app.services.authors import author_keys
from app.services.title_match import names_from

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


async def reconcile_name_keys(db, *, full: bool | None = None) -> int:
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
    """
    if full is None:
        has_keys = await db.scalar(select(TitleNameKey.title_id).limit(1))
        has_titles = await db.scalar(select(Title.id).limit(1))
        full = has_titles is not None and has_keys is None
    if full:
        names, _ = await load_name_index(db)
        await db.execute(delete(TitleNameKey))
        await db.execute(delete(TitleNameKeyQueue))
        rows = [{"title_id": title_id, "name_key": key}
                for key, title_ids in names.items() for title_id in title_ids]
        for chunk in _chunks(rows):
            await db.execute(insert(TitleNameKey), chunk)
        await db.commit()
        return len(rows)

    queued = (await db.execute(select(TitleNameKeyQueue.title_id))).scalars().all()
    if not queued:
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
