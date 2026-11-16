"""Conflict-safe metadata refresh for titles imported from MWX sources."""

import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.models import SourceTitleMapping, Title, TitleArtwork, TitleGenre, is_local_title
from app.services.chapter_providers import (
    chapter_provider_registry,
    is_mwx_provider as belongs_to_mwx,
)
from app.services.chapter_providers.base import CatalogMetadataProvider
from app.services.chapter_providers.mwx import plain
from app.services.authors import author_names, link_authors
from app.services.content_rating import EXPLICIT, from_genres
from app.services.genres import normalize_genre_name, resolve_genre_id


def is_mwx_provider(provider) -> bool:
    return (
        belongs_to_mwx(provider)
        and isinstance(provider, CatalogMetadataProvider)
    )


def cover_proxy_url(title_id: int, source_key: str | None = None) -> str:
    """Where an imported title's cover is read from, as a path.

    Relative on purpose: this value is stored, and an origin stored next to it
    is a domain change turned into an UPDATE. `services/cover_urls.py` puts the
    origin in front of it when the row is read.
    """
    path = f"/api/mwx/covers/{title_id}"
    return f"{path}?source={source_key}" if source_key else path


async def upsert_snapshot_artwork(
    db, title_id: int, source_key: str, snapshot: dict,
) -> None:
    """Store one stable cover role for each mapped MWX metadata source."""
    if not snapshot.get("cover_image") or not source_key.startswith("mwx-"):
        return
    row = await db.scalar(select(TitleArtwork).where(
        TitleArtwork.title_id == title_id,
        TitleArtwork.source_key == source_key,
        TitleArtwork.source_image_id == "primary",
    ))
    if row is None:
        row = TitleArtwork(
            title_id=title_id,
            source_key=source_key,
            source_image_id="primary",
        )
        db.add(row)
    row.image_url = cover_proxy_url(title_id, source_key)
    row.kind = "poster"
    row.sort_order = 100


def metadata_snapshot(provider, metadata: dict) -> dict:
    raw_title = plain(metadata.get("title", "")).strip(" |")
    raw_title = re.sub(r"\s*\[Doujinshi\]$", "", raw_title, flags=re.I)
    names = [raw_title, *re.split(r"\s*[|]\s*|\s+/\s+", raw_title)]
    # A final bracket commonly qualifies a name with its author, language or
    # year, so keep the name in front of it too. A bracket in the middle is part
    # of the work's name: turning "One Piece (Nami Saga) -Chopper's Awakening-"
    # into the alias "One Piece" attached an unrelated doujinshi to the manga.
    bracketless = re.sub(r"\s*\([^()]{1,80}\)\s*$", "", raw_title).strip()
    if bracketless != raw_title and bracketless:
        names.append(bracketless)
    names += list(metadata.get("alt_titles", []))
    names = list(dict.fromkeys(plain(name) for name in names if plain(name)))
    primary = names[0] if names else raw_title
    status = {"complete": "completed", "single": "completed"}.get(
        metadata.get("status"), metadata.get("status") or None
    )
    language = getattr(provider, "language", None) or next(iter(provider.capabilities.supported_languages))
    raw_genres = [plain(name) for name in metadata.get("genres", []) if plain(name)]
    # A normal title has a small, bounded tag list. Hundreds of values means a
    # legacy MWX selector escaped its genre container and is walking the page
    # (Rawkuma changed markup this way). Do not salvage a partly corrupt list:
    # navigation labels such as "Chapter 1" look syntactically valid.
    safe_genres = [] if len(raw_genres) > 32 else list(dict.fromkeys(
        normalized for name in raw_genres
        if (normalized := normalize_genre_name(name))
    ))
    spec = getattr(provider, "spec", None)
    source_is_adult = bool(spec.get("adult", False)) if isinstance(spec, dict) else False
    parser = str(getattr(provider, "parser", ""))
    content_rating = (
        EXPLICIT if parser == "hentai2read"
        else from_genres(safe_genres, mature=bool(metadata.get("is_mature", False) or source_is_adult))
    )
    return {
        "title": primary,
        "language": language,
        "localized_title": primary,
        "alt_titles": names,
        "description": plain(metadata.get("summary", "")) or None,
        "cover_image": metadata.get("cover") or None,
        "status": status,
        "content_rating": content_rating,
        "is_adult": content_rating in {"suggestive", "explicit"},
        "genres": safe_genres,
        "authors": author_names(metadata.get("author")),
        # --- the shared part of the schema, which MWX mostly cannot fill ---
        # Every key below is optional by construction: a snapshot stored before
        # they existed simply lacks them, and `apply_snapshot` reads a missing
        # key as "this source has no opinion", which is the correct answer for
        # the ~40k rows already in the table. Nothing backfills them.
        #
        # The source's own id for this title, when it is something other than
        # the address we fetched it from. MWX titles are identified by their
        # URL, which is already the mapping key, so there is nothing to carry.
        "external_title_id": None,
        # The scalar `language`/`localized_title` pair above says the same
        # thing for a single-language source and is what `apply_snapshot`
        # reads; these are for a source that carries several at once.
        "localized_titles": {language: primary},
        "languages": [language],
        # The MWX engine extracts title, uniq, author, summary, cover and
        # rating and nothing else (vendor/mwx/engine.py), so these stay None
        # until a parser is taught to find them. Deliberately absent from
        # `apply_snapshot`'s field loop: a source that never fills them has no
        # business writing over a value the catalogue learned elsewhere.
        "type": None,
        "year": None,
        "chapter_count_hint": None,
        # Authorship with the role kept. `authors` stays a flat list of strings
        # on purpose -- `author_keys` filters on isinstance(name, str), so
        # retyping it would silently cost the title matcher its author signal.
        # MWX strips role prefixes before it ever gets here, so it reports
        # none, which reads as "no role information" rather than "all authors".
        "credits": [],
    }


def enforce_source_age_rating(title: Title, snapshot: dict) -> None:
    """Keep the most restrictive rating reported by any attached source."""
    from app.services.content_rating import most_restrictive

    override = getattr(title, "content_rating_override", None)
    title.content_rating = override or most_restrictive(
        getattr(title, "content_rating", "suggestive" if title.is_adult else "safe"),
        snapshot.get("content_rating"),
    )
    title.is_adult = title.content_rating in {"suggestive", "explicit"}


def apply_snapshot(title: Title, previous: dict | None, current: dict) -> None:
    """Apply source values without replacing fields edited after the last pass."""
    for field in ("title", "description", "cover_image", "status"):
        value = current.get(field)
        if value in (None, ""):
            continue
        old_value = previous.get(field) if previous else None
        existing = getattr(title, field)
        if existing in (None, "") or (previous is not None and existing == old_value):
            setattr(title, field, value)

    language = current["language"]
    localized = dict(title.localized_titles or {})
    old_localized = previous.get("localized_title") if previous else None
    if not localized.get(language) or (
        previous is not None and localized.get(language) == old_localized
    ):
        localized[language] = current["localized_title"]
    title.localized_titles = localized

    title.alt_titles = list(dict.fromkeys([*(title.alt_titles or []), *current["alt_titles"]]))
    # One source refresh may raise the restriction. Lowering it needs a full
    # reconciliation across every attached source, otherwise the last source
    # refreshed could expose content another source classifies as explicit.
    enforce_source_age_rating(title, current)
    from app.services.content_moderation import apply_automatic_moderation
    apply_automatic_moderation(
        title,
        genre_names=[*(genre.name for genre in getattr(title, "genres", [])), *current.get("genres", [])],
        source_snapshots=[current],
    )


async def refresh_mwx_metadata(db) -> dict:
    mappings = (await db.execute(
        select(SourceTitleMapping)
        .join(Title)
        .options(selectinload(SourceTitleMapping.title).selectinload(Title.genres))
    )).scalars().all()
    report = {"updated": 0, "skipped_external": 0, "failed": []}
    for mapping in mappings:
        try:
            provider = chapter_provider_registry.get(mapping.source_key)
        except LookupError:
            continue
        if not is_mwx_provider(provider):
            continue
        if not is_local_title(mapping.title.mangadex_id):
            report["skipped_external"] += 1
            continue
        try:
            snapshot = (await provider.catalog_metadata(
                mapping.source_title_id
            )).snapshot
            apply_snapshot(mapping.title, mapping.metadata_snapshot, snapshot)
            await upsert_snapshot_artwork(
                db, mapping.title_id, mapping.source_key, snapshot,
            )
            existing_genre_ids = {genre.id for genre in mapping.title.genres}
            for name in snapshot["genres"]:
                genre_id = await resolve_genre_id(db, name)
                if genre_id is not None and genre_id not in existing_genre_ids:
                    db.add(TitleGenre(title_id=mapping.title_id, genre_id=genre_id))
                    existing_genre_ids.add(genre_id)
            await link_authors(db, mapping.title_id, snapshot["authors"], snapshot.get("credits"))
            mapping.metadata_snapshot = snapshot
            mapping.metadata_refreshed_at = datetime.now(timezone.utc)
            await db.commit()
            report["updated"] += 1
        except Exception as exc:
            await db.rollback()
            report["failed"].append({"source": mapping.source_key, "title_id": mapping.title_id, "error": str(exc)})
    return report
