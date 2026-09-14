"""One place to validate a genre label and find the row it belongs to.

The catalogue filter only works if sources that do not share a language land
on the same row: MangaDex sends "Action", Shikimori sends "Экшен", and one
scraper has sent "экшн", "экшен" and "экщн". Slugging the label was supposed
to do that and instead founded a row per spelling, so the lookup now goes
through the alias table, and a label with no alias is skipped rather than
made into a genre. Adding to the vocabulary is an edit to
`app/services/genre_vocabulary.py`, which is a decision, not an import.
"""
from __future__ import annotations

import html
import logging
import re
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Genre, GenreAlias
from app.services.genre_vocabulary import alias_key

logger = logging.getLogger(__name__)


_SPACE = re.compile(r"\s+")
_ONLY_COUNTER = re.compile(r"^\d+(?:[.,]\d+)?(?:[km])?$", re.IGNORECASE)
_RELATIVE_TIME = re.compile(r"^\d+\s+(?:minutes?|hours?|days?|months?|years?)\s+ago$", re.IGNORECASE)
_FORBIDDEN = re.compile(r"[<>{};=]|https?://|/wp-|(?:^|\s)(?:var|function|@font-face)(?:\s|\{|$)", re.IGNORECASE)
_UI_COPY = {
    "home", "library", "bookmark", "history", "premium", "leaderboard",
    "guest", "login", "search", "loading", "download", "summary", "ratings",
    "favorites", "type", "released", "serialization", "last updates",
    "show more", "share", "official web publication", "manga",
}


def normalize_genre_name(value: object) -> str | None:
    """Return a safe human genre/tag label or ``None`` for parser noise.

    External HTML parsers are not trusted metadata sources.  A broken selector
    must not turn CSS, JSON-LD, counters, or navigation labels into catalogue
    filters.  This deliberately accepts Unicode and normal manga labels such as
    ``Boys' Love``, ``Sci-Fi`` and ``4-koma``.
    """
    if not isinstance(value, str):
        return None
    name = _SPACE.sub(" ", html.unescape(value)).strip(" -–—|•")
    if not (2 <= len(name) <= 64):
        return None
    if _FORBIDDEN.search(name) or _ONLY_COUNTER.fullmatch(name) or _RELATIVE_TIME.fullmatch(name):
        return None
    if name.casefold() in _UI_COPY:
        return None
    letters = sum(char.isalpha() for char in name)
    # A tag needs real words; a numeric rating/view count is never a genre.
    if letters < 2 or letters / len(name) < 0.25:
        return None
    return name


def genre_slug(name: str) -> str:
    return name.lower().replace(" ", "-").replace("/", "-")


async def resolve_genre_id(db: AsyncSession, name: str) -> int | None:
    """The id of the genre this label means, or ``None`` if we do not know it.

    Returning ``None`` is the point: an unrecognised label used to become a
    new filter option, and a catalogue whose vocabulary anyone can extend is
    a catalogue nobody can filter. Unknown labels are logged so a real new
    tag can be added to the vocabulary deliberately.
    """
    normalized = normalize_genre_name(name)
    if normalized is None:
        return None
    key = alias_key(normalized)
    genre_id = await db.scalar(select(GenreAlias.genre_id).where(GenreAlias.alias == key))
    if genre_id is None:
        # Written before the alias table existed, or seeded by hand.
        genre_id = await db.scalar(select(Genre.id).where(Genre.slug == genre_slug(normalized)))
    if genre_id is None:
        logger.info("Ярлык вне словаря жанров, пропущен: %r", normalized)
    return genre_id


async def resolve_filter_slugs(
    db: AsyncSession, values: Sequence[str] | None
) -> tuple[list[int], list[str]]:
    """Turn what a catalogue link carries into genre ids and canonical slugs.

    A link outlives the vocabulary it was written against. `?genre=драма`
    pointed at a row the merge deleted and `?genre=yuri` at one it folded into
    Girls' Love; both still name a genre we have, so both keep working. The
    canonical slugs come back alongside the ids so the page can rewrite its
    address bar rather than leave a dead spelling in it.

    Order is the caller's, duplicates and unknown labels are dropped: a filter
    the vocabulary cannot place would otherwise silently match nothing and read
    as an empty catalogue rather than a typo.
    """
    keys = [alias_key(value) for value in (values or []) if value and value.strip()]
    if not keys:
        return [], []
    rows = (await db.execute(
        select(GenreAlias.alias, Genre.id, Genre.slug)
        .join(Genre, Genre.id == GenreAlias.genre_id)
        .where(GenreAlias.alias.in_(set(keys)))
    )).all()
    by_key = {alias: (genre_id, slug) for alias, genre_id, slug in rows}

    ids: list[int] = []
    slugs: list[str] = []
    for key in keys:
        found = by_key.get(key)
        if found is None or found[0] in ids:
            continue
        ids.append(found[0])
        slugs.append(found[1])
    return ids, slugs
