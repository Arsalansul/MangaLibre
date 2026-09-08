"""One place to turn a genre name into a genre row.

The slug is what makes the catalogue's genre filter work across sources that do
not share a language: the database is seeded with Russian names and English
slugs, MangaDex sends "Action", Shikimori sends both "Action" and "Экшен". Feed
this the English name from either and they land on the same row, which is the
row the filter on the catalogue page already links to.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Genre


def genre_slug(name: str) -> str:
    return name.lower().replace(" ", "-").replace("/", "-")


async def get_or_create_genre(db: AsyncSession, name: str) -> int:
    slug = genre_slug(name)
    genre = await db.scalar(select(Genre).where(Genre.slug == slug))
    if genre is None:
        genre = Genre(name=name, slug=slug)
        db.add(genre)
        await db.flush()
    return genre.id
