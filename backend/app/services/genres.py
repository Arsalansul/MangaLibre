"""One place to validate and turn a genre name into a genre row.

The slug is what makes the catalogue's genre filter work across sources that do
not share a language: the database is seeded with Russian names and English
slugs, MangaDex sends "Action", Shikimori sends both "Action" and "Экшен". Feed
this the English name from either and they land on the same row, which is the
row the filter on the catalogue page already links to.
"""
from __future__ import annotations

import html
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Genre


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


async def get_or_create_genre(db: AsyncSession, name: str) -> int:
    normalized = normalize_genre_name(name)
    if normalized is None:
        raise ValueError("Invalid genre name")
    slug = genre_slug(normalized)
    genre = await db.scalar(select(Genre).where(Genre.slug == slug))
    if genre is None:
        genre = Genre(name=normalized, slug=slug)
        db.add(genre)
        await db.flush()
    return genre.id
