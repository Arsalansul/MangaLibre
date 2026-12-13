"""Bounded restoration of missing MWX genre links through provider metadata."""
from sqlalchemy import exists, select
from sqlalchemy.orm import selectinload

from app.models.models import SourceTitleMapping, Title, TitleGenre
from app.services.content_moderation import QUARANTINED, apply_automatic_moderation, is_title_public, public_title_clause
from app.services.genres import resolve_genre_id
from app.services.mwx_metadata import enforce_source_age_rating

SOURCES = ("mwx-mangapoisk", "mwx-mangarawclub", "mwx-unicomics", "mwx-weebcentral")


async def candidates(db, source, after_id=0, limit=20, title_id=None):
    if source not in SOURCES or not 1 <= limit <= 500:
        raise ValueError("Unsupported source or limit (1..500)")
    query = select(SourceTitleMapping.id, SourceTitleMapping.title_id,
                   SourceTitleMapping.source_title_id).join(Title).where(
        SourceTitleMapping.source_key == source,
        SourceTitleMapping.id > after_id,
        public_title_clause(),
        ~exists().where(TitleGenre.title_id == Title.id),
    )
    if title_id is not None:
        query = query.where(Title.id == title_id)
    return (await db.execute(query.order_by(SourceTitleMapping.id).limit(limit))).all()


async def restore(db, mapping_id, source, source_title_id, snapshot):
    """Caller owns commit/rollback. Recheck identity and eligibility after fetch."""
    if source not in SOURCES:
        raise ValueError("Unsupported source")
    mapping = await db.scalar(select(SourceTitleMapping).where(
        SourceTitleMapping.id == mapping_id,
        SourceTitleMapping.source_key == source,
        SourceTitleMapping.source_title_id == source_title_id,
    ).with_for_update())
    if mapping is None:
        return {"status": "mapping_changed", "added": 0}
    title = await db.scalar(select(Title).where(Title.id == mapping.title_id)
                            .options(selectinload(Title.genres)).with_for_update())
    if not is_title_public(title) or title.genres:
        return {"status": "no_longer_eligible", "added": 0}
    ids = set()
    for name in snapshot.get("genres", []):
        genre_id = await resolve_genre_id(db, name)
        if genre_id is not None:
            ids.add(genre_id)
    if not ids:
        return {"status": "no_known_genres", "added": 0}
    for genre_id in sorted(ids):
        db.add(TitleGenre(title_id=title.id, genre_id=genre_id))
    # Keep unrelated snapshot fields and editorial metadata unchanged. This is
    # a genre repair, not a full metadata refresh or a chapter synchronization.
    mapping.metadata_snapshot = {**(mapping.metadata_snapshot or {}), "genres": snapshot["genres"]}
    enforce_source_age_rating(title, snapshot)
    apply_automatic_moderation(title, genre_names=snapshot["genres"], source_snapshots=[snapshot])
    public_after = is_title_public(title)
    if not public_after and title.moderation_status != QUARANTINED:
        title.moderation_status = QUARANTINED
        title.moderation_reason = "restricted_content_rating"
    await db.flush()
    return {"status": "restored", "added": len(ids), "public_after": public_after,
            "moderation_status": title.moderation_status}
