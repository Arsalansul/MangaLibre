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

from sqlalchemy import select

from app.models.models import Author, Title, TitleAuthor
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
