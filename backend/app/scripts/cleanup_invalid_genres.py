"""Remove parser noise from the shared genre/tag catalogue.

Run once after deploying the genre validation guard:
    docker compose exec -T backend python -m app.scripts.cleanup_invalid_genres
"""
from __future__ import annotations

import asyncio

from sqlalchemy import delete, select

from app.database.session import async_session
from app.models.models import Genre, SourceTitleMapping, TitleGenre
from app.services.genres import normalize_genre_name


async def run() -> None:
    async with async_session() as db:
        genres = (await db.execute(select(Genre))).scalars().all()
        bad_ids = [genre.id for genre in genres if normalize_genre_name(genre.name) is None]
        mappings = (await db.execute(select(SourceTitleMapping))).scalars().all()
        contaminated_title_ids = {
            mapping.title_id
            for mapping in mappings
            if isinstance(mapping.metadata_snapshot, dict)
            and isinstance(mapping.metadata_snapshot.get("genres"), list)
            and len(mapping.metadata_snapshot["genres"]) > 32
        }
        if not bad_ids and not contaminated_title_ids:
            print("No invalid genres found.")
            return
        removed_links = 0
        if bad_ids:
            removed_links += (await db.execute(
                delete(TitleGenre).where(TitleGenre.genre_id.in_(bad_ids))
            )).rowcount or 0
        if contaminated_title_ids:
            # Genre rows have no source provenance. A malformed parser may have
            # produced labels that look harmless ("Chapter 1"), so clear this
            # title's imported genre set rather than leave latent UI noise.
            removed_links += (await db.execute(
                delete(TitleGenre).where(TitleGenre.title_id.in_(contaminated_title_ids))
            )).rowcount or 0
        orphan_ids = (await db.execute(
            select(Genre.id).outerjoin(TitleGenre).where(TitleGenre.genre_id.is_(None))
        )).scalars().all()
        removed_genres = 0
        if orphan_ids:
            removed_genres = (await db.execute(
                delete(Genre).where(Genre.id.in_(orphan_ids))
            )).rowcount or 0
        await db.commit()
        print(
            f"Removed {removed_links} title-genre links and {removed_genres} orphaned genres "
            f"from {len(contaminated_title_ids)} contaminated titles."
        )


if __name__ == "__main__":
    asyncio.run(run())
