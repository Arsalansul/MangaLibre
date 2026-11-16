import asyncio
import logging
import re
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from typing import Dict, Any, List
from datetime import datetime, timezone

import httpx
from tenacity import RetryError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models.models import (
    Author,
    Chapter,
    Genre,
    LogicalChapter,
    SourceRelease,
    SourceTitleMapping,
    Title,
    TitleArtwork,
    TitleAuthor,
    TitleGenre,
    TitleRelation,
)
from app.core.config import get_settings
from app.services.chapter_providers import (
    ChapterProvider,
    SourceChapter,
    chapter_provider_registry,
)
from app.services.cover_urls import upstream_cover_url
from app.services.genres import resolve_genre_id
from app.services.mangadex_service import mangadex_service

logger = logging.getLogger(__name__)
settings = get_settings()

# No title has ten thousand chapters, and a source that claims otherwise is
# describing a bug rather than a manga.
WHOLE_FEED = 10_000

# ON CONFLICT is spelled per dialect, and both spellings have to be here: the
# tests run on SQLite and production runs on PostgreSQL, so a branch that only
# knew one of them would leave the other unexercised until it failed live.
_INSERT_BY_DIALECT = {"postgresql": pg_insert, "sqlite": sqlite_insert}

# Rows per INSERT. A title can carry a few thousand chapters and a release row
# spends eleven columns on each, which overruns the 65535 bind parameters
# PostgreSQL accepts in one statement.
INSERT_CHUNK = 500


def _chunks(values: list, size: int = INSERT_CHUNK):
    for start in range(0, len(values), size):
        yield values[start:start + size]


async def _insert_ignoring_duplicates(db, model, rows: list[dict]) -> int:
    """Write what is not there yet, and report how much somebody else wrote.

    Between reading a table and writing what it lacks, another sync of the same
    title inserts the same key, and the unique constraint fails the whole
    statement -- taking every correct row in it down too, and in PostgreSQL the
    transaction with them. DO NOTHING makes the loser's write a no-op instead.

    The conflict target is deliberately unnamed: source_releases carries two
    unique indexes (uq_source_release_identity and the implicit one on
    legacy_chapter_id), and naming only the first would leave the second free to
    fail the statement -- exactly the failure being fixed here.

    Correct only under READ COMMITTED, which is what session.py leaves in place:
    at REPEATABLE READ or above PostgreSQL answers DO NOTHING with a
    serialization error rather than skipping the row.

    Callers that need ids must re-select. A skipped row returns nothing, and a
    row written this way never enters the session's identity map.
    """
    if not rows:
        return 0
    dialect = db.bind.dialect.name
    if dialect not in _INSERT_BY_DIALECT:
        raise RuntimeError(f"No ON CONFLICT spelling for dialect {dialect!r}")
    statement = _INSERT_BY_DIALECT[dialect]
    written = 0
    for chunk in _chunks(rows):
        result = await db.execute(
            statement(model).values(chunk).on_conflict_do_nothing()
        )
        written += result.rowcount
    return len(rows) - written


RELATED_TYPE_ALIASES = {"adapted_from": "based_on"}
RELATED_TYPES = {"prequel", "sequel", "spin_off", "side_story", "adaptation", "based_on", "doujinshi", "main_story"}
INVERSE_RELATION = {
    "prequel": "sequel", "sequel": "prequel",
    "spin_off": "main_story", "side_story": "main_story",
    "main_story": "spin_off", "adaptation": "based_on",
    "based_on": "adaptation", "doujinshi": "main_story",
}


class SyncService:
    """Синхронизация данных из MangaDex в локальную БД"""

    def __init__(
        self,
        db: AsyncSession,
        chapter_provider: ChapterProvider | None = None,
    ):
        self.db = db
        self.chapter_provider = chapter_provider or chapter_provider_registry.get(
            settings.CHAPTER_PROVIDER
        )

    @staticmethod
    def _normalize_created_at_for_mangadex(value: str | None) -> str | None:
        """MangaDex accepts ISO timestamps without timezone offset in createdAtSince."""
        if not value:
            return None

        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value

        if dt.tzinfo is None:
            return dt.strftime("%Y-%m-%dT%H:%M:%S")

        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")

    @staticmethod
    def _normalize_chapter_languages(values: Any) -> List[str]:
        """Return stable MangaDex language codes without duplicates.

        MangaDex normally returns lower-case BCP-47-like codes, but treating
        the payload defensively avoids storing duplicates such as ``pt_BR``
        and ``pt-br`` or invalid non-string values.
        """
        if not isinstance(values, list):
            return []

        normalized = {
            value.strip().lower().replace("_", "-")
            for value in values
            if isinstance(value, str) and value.strip()
        }
        return sorted(normalized)

    @staticmethod
    def _parse_chapter_count_hint(value: Any) -> int | None:
        """Convert MangaDex ``lastChapter`` to a bounded integer estimate."""
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            return None
        raw = str(value).strip()
        if not re.fullmatch(r"\d+(?:\.\d+)?", raw):
            return None
        try:
            parsed = Decimal(raw)
        except InvalidOperation:
            return None
        if not parsed.is_finite() or parsed < 0 or parsed > 2_147_483_647:
            return None
        return int(parsed.to_integral_value(rounding=ROUND_CEILING))

    @staticmethod
    def _extract_title(manga_data: Dict[str, Any]) -> Dict[str, Any]:
        """Извлечь данные тайтла из ответа MangaDex"""
        attributes = manga_data.get("attributes", {})

        # Title: prefer ru, then en, then first available
        title_dict = dict(attributes.get("title", {}))
        title = title_dict.get("ru") or title_dict.get("en") or ""
        if not title and title_dict:
            title = list(title_dict.values())[0]

        # Alt titles
        alt_titles_raw = attributes.get("altTitles", [])
        alt_titles = []
        for alt in alt_titles_raw:
            for lang, val in alt.items():
                alt_titles.append(val)
                # MangaDex often keeps translations (including Russian) only
                # in altTitles. Preserve the first canonical value per language
                # so display and catalog filtering use the complete title set.
                title_dict.setdefault(lang, val)

        # Description
        description_dict = attributes.get("description", {})
        description = description_dict.get("ru") or description_dict.get("en") or ""

        # Tags → genres
        tags = attributes.get("tags", [])
        genre_names = []
        for tag in tags:
            tag_name = tag.get("attributes", {}).get("name", {})
            name = tag_name.get("ru") or tag_name.get("en") or ""
            if name:
                genre_names.append(name)

        # Status
        status = attributes.get("status", "ongoing")
        status_map = {
            "ongoing": "ongoing",
            "completed": "completed",
            "hiatus": "hiatus",
            "cancelled": "cancelled",
        }

        # Year
        year = attributes.get("year")

        # Content rating
        from app.services.content_rating import from_genres, from_mangadex, most_restrictive
        content_rating = most_restrictive(
            from_mangadex(attributes.get("contentRating", "safe")),
            from_genres(genre_names),
        )

        # Type
        manga_type = attributes.get("originalLanguage", "")
        type_map = {
            "ko": "manhwa",
            "ja": "manga",
            "zh": "manhua",
        }
        title_type = type_map.get(manga_type, "manga")

        raw_available_languages = attributes.get("availableTranslatedLanguages")
        available_chapter_languages = (
            SyncService._normalize_chapter_languages(raw_available_languages)
            if raw_available_languages is not None
            else None
        )
        chapter_count_hint = (
            SyncService._parse_chapter_count_hint(attributes.get("lastChapter"))
            if attributes.get("lastChapter") is not None
            else None
        )

        return {
            "mangadex_id": manga_data.get("id"),
            "title": title,
            "localized_titles": title_dict,
            "alt_titles": alt_titles,
            "description": description,
            "status": status_map.get(status, "ongoing"),
            "type": title_type,
            "year": year,
            "content_rating": content_rating,
            "is_adult": content_rating in {"suggestive", "explicit"},
            "available_chapter_languages": available_chapter_languages,
            "chapter_count_hint": chapter_count_hint,
            "genre_names": genre_names,
        }

    @staticmethod
    def _keep_names_the_catalogue_does_not_carry(title: Title, extracted: Dict[str, Any]) -> None:
        """MangaDex is authoritative for the names it has, silent about the rest.

        A team may add a name to a title it translates -- in practice the
        Russian one, for a work MangaDex carries under romaji only -- and that
        name is both what the site displays and the only thing making the title
        findable by anyone searching in Russian. Replacing the two name fields
        wholesale deleted it on the next catalogue pass, and that pass runs
        daily, so the name would not have survived the week.
        """
        extracted["localized_titles"] = {
            **(title.localized_titles or {}),
            **(extracted.get("localized_titles") or {}),
        }
        incoming = list(extracted.get("alt_titles") or [])
        carried = {name.casefold() for name in incoming}
        extracted["alt_titles"] = incoming + [
            name for name in (title.alt_titles or []) if name.casefold() not in carried
        ]

    @staticmethod
    def _extract_cover_url(manga_data: Dict[str, Any], relationships: List[Dict]) -> str:
        """Построить URL обложки из relationships"""
        for rel in relationships:
            if rel.get("type") == "cover_art":
                file_name = rel.get("attributes", {}).get("fileName")
                manga_id = manga_data.get("id")
                if file_name and manga_id:
                    return upstream_cover_url(manga_id, f"{file_name}.256.jpg")
        return ""

    @staticmethod
    def _extract_artworks(manga_data: Dict[str, Any], relationships: List[Dict]) -> list[dict[str, Any]]:
        """Normalize every portrait cover while MangaDex field names are in scope."""
        manga_id = str(manga_data.get("id") or "").strip()
        if not manga_id:
            return []
        artworks: dict[str, dict[str, Any]] = {}
        for position, rel in enumerate(relationships):
            if rel.get("type") != "cover_art":
                continue
            file_name = str(rel.get("attributes", {}).get("fileName") or "").strip()
            if not file_name:
                continue
            source_image_id = str(rel.get("id") or file_name).strip()
            artworks.setdefault(source_image_id, {
                "source_image_id": source_image_id,
                "image_url": upstream_cover_url(manga_id, f"{file_name}.256.jpg"),
                "kind": "poster",
                "sort_order": (position + 1) * 10,
            })
        return list(artworks.values())

    async def _upsert_artworks(self, title_id: int, source_key: str, artworks: list[dict[str, Any]]) -> None:
        """Refresh stable roles without erasing the last valid non-empty snapshot."""
        if not artworks:
            return
        existing = {
            row.source_image_id: row
            for row in (await self.db.scalars(select(TitleArtwork).where(
                TitleArtwork.title_id == title_id,
                TitleArtwork.source_key == source_key,
            ))).all()
        }
        for artwork in artworks:
            row = existing.get(artwork["source_image_id"])
            if row is None:
                row = TitleArtwork(
                    title_id=title_id,
                    source_key=source_key,
                    source_image_id=artwork["source_image_id"],
                )
                self.db.add(row)
            row.image_url = artwork["image_url"]
            row.kind = artwork["kind"]
            row.sort_order = artwork["sort_order"]

    @staticmethod
    def _extract_authors(relationships: List[Dict]) -> List[Dict[str, str]]:
        """Извлечь авторов и художников из relationships"""
        authors = []
        for rel in relationships:
            if rel.get("type") in ("author", "artist"):
                name = rel.get("attributes", {}).get("name")
                role = rel.get("type")  # "author" or "artist"
                if name:
                    authors.append({"name": name, "role": role})
        return authors

    async def _resolve_genre_id(self, name: str) -> int | None:
        return await resolve_genre_id(self.db, name)

    async def _sync_title_relations(self, title: Title, relationships: List[Dict]) -> None:
        for relationship in relationships:
            if relationship.get("type") != "manga" or not relationship.get("id"):
                continue
            raw_type = relationship.get("related") or relationship.get("attributes", {}).get("relation")
            relation_type = RELATED_TYPE_ALIASES.get(raw_type, raw_type)
            if relation_type not in RELATED_TYPES or relationship["id"] == title.mangadex_id:
                continue
            exists = await self.db.scalar(select(TitleRelation.id).where(
                TitleRelation.title_id == title.id,
                TitleRelation.related_mangadex_id == relationship["id"],
                TitleRelation.relation_type == relation_type,
            ))
            if not exists:
                self.db.add(TitleRelation(
                    title_id=title.id,
                    related_mangadex_id=relationship["id"],
                    relation_type=relation_type,
                ))

            related_title = await self.db.scalar(select(Title).where(Title.mangadex_id == relationship["id"]))
            inverse_type = INVERSE_RELATION[relation_type]
            if related_title is not None:
                inverse_exists = await self.db.scalar(select(TitleRelation.id).where(
                    TitleRelation.title_id == related_title.id,
                    TitleRelation.related_mangadex_id == title.mangadex_id,
                    TitleRelation.relation_type == inverse_type,
                ))
                if not inverse_exists:
                    self.db.add(TitleRelation(
                        title_id=related_title.id,
                        related_mangadex_id=title.mangadex_id,
                        relation_type=inverse_type,
                    ))

    async def sync_manga(self, manga_data: Dict[str, Any]) -> Title:
        """Синхронизировать один тайтл из MangaDex.

        Для startup seed используется metadata-only подход: тайтл сохраняется
        без предварительной проверки chapters, потому что это отдельная задача
        и должна происходить по мере открытия конкретного title.
        """
        extracted = self._extract_title(manga_data)
        relationships = manga_data.get("relationships", [])
        cover_url = self._extract_cover_url(manga_data, relationships)
        artworks = self._extract_artworks(manga_data, relationships)
        authors = self._extract_authors(relationships)

        mangadex_id = extracted.pop("mangadex_id")
        genre_names = extracted.pop("genre_names")

        # Upsert title. The source mapping is asked first and the column only
        # as a fallback, because the column is not this work's identity: a
        # title created here keeps its "local:" id for good -- `api/teams.py`
        # gates a team's right to edit its own title on exactly that prefix --
        # so a MangaDex work that was matched to one is named by the mapping
        # alone. Reading the column by itself made every such title a second
        # row, and the second row then collided on uq_source_title_identity.
        title = None
        mapping = (await self.db.execute(
            select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == "mangadex",
                SourceTitleMapping.source_title_id == mangadex_id,
            )
        )).scalar_one_or_none()
        if mapping is not None:
            title = await self.db.get(Title, mapping.title_id)
        if title is None:
            title = (await self.db.execute(
                select(Title).where(Title.mangadex_id == mangadex_id)
            )).scalar_one_or_none()

        if title:
            self._keep_names_the_catalogue_does_not_carry(title, extracted)
            from app.services.content_rating import most_restrictive
            extracted["content_rating"] = (
                getattr(title, "content_rating_override", None)
                or most_restrictive(
                    getattr(
                        title,
                        "content_rating",
                        "suggestive" if getattr(title, "is_adult", False) else "safe",
                    ),
                    extracted["content_rating"],
                )
            )
            extracted["is_adult"] = extracted["content_rating"] in {"suggestive", "explicit"}
            for key, val in extracted.items():
                if key in {"available_chapter_languages", "chapter_count_hint"} and val is None:
                    # Some reduced MangaDex payloads omit this aggregate. Such
                    # a response must not erase languages learned previously.
                    continue
                setattr(title, key, val)
            if cover_url:
                title.cover_image = cover_url
        else:
            if extracted["available_chapter_languages"] is None:
                extracted["available_chapter_languages"] = []
            title = Title(
                mangadex_id=mangadex_id,
                cover_image=cover_url,
                **extracted,
            )
            self.db.add(title)

        await self.db.flush()
        await self._upsert_artworks(title.id, "mangadex", artworks)
        source_mapping = (await self.db.execute(
            select(SourceTitleMapping).where(
                SourceTitleMapping.title_id == title.id,
                SourceTitleMapping.source_key == "mangadex",
            )
        )).scalar_one_or_none()
        if source_mapping is None:
            self.db.add(SourceTitleMapping(
                title_id=title.id,
                source_key="mangadex",
                source_title_id=mangadex_id,
                confirmed=True,
            ))
        await self._sync_title_relations(title, relationships)

        # Sync genres
        for genre_name in genre_names:
            genre_id = await self._resolve_genre_id(genre_name)
            if genre_id is None:
                continue
            existing = await self.db.execute(
                select(TitleGenre).where(
                    TitleGenre.title_id == title.id,
                    TitleGenre.genre_id == genre_id,
                )
            )
            if not existing.scalar_one_or_none():
                self.db.add(TitleGenre(title_id=title.id, genre_id=genre_id))

        # Sync authors
        for author_data in authors:
            result = await self.db.execute(
                select(Author).where(
                    Author.name == author_data["name"],
                    Author.role == author_data["role"],
                )
            )
            author = result.scalar_one_or_none()
            if not author:
                author = Author(name=author_data["name"], role=author_data["role"])
                self.db.add(author)
                await self.db.flush()

            existing = await self.db.execute(
                select(TitleAuthor).where(
                    TitleAuthor.title_id == title.id,
                    TitleAuthor.author_id == author.id,
                )
            )
            if not existing.scalar_one_or_none():
                self.db.add(TitleAuthor(title_id=title.id, author_id=author.id))

        from app.services.content_moderation import apply_automatic_moderation
        apply_automatic_moderation(
            title,
            genre_names=genre_names,
            source_snapshots=[manga_data],
        )

        logger.info(f"Synced title: {title.title} (id={title.id})")
        return title

    async def _sync_manga_batch(self, manga_list: List[Dict[str, Any]]) -> int:
        """Persist one API page in a single transaction."""
        count = 0
        try:
            for manga_data in manga_list:
                manga_id = manga_data.get("id")
                if not manga_id:
                    logger.warning("Skipping MangaDex item without id")
                    continue
                await self.sync_manga(manga_data)
                count += 1
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            logger.exception("Rolling back MangaDex page after an item failed")
            raise
        return count

    async def _fetch_all_chapters(self, source_title_id: str, language: str) -> List[SourceChapter]:
        """Fetch a provider's complete chapter feed, in as few calls as it takes.

        Only MangaDex really paginates. The scrapers behind the Nyora bridge
        answer one request with a title's whole chapter list and then slice it,
        so walking them page by page re-fetched -- and had the bridge re-parse
        -- that entire list once per page: thirty-eight identical scrapes for a
        thirty-eight-hundred-chapter title, until one of them ran past the
        thirty-second timeout and the title was dropped having stored nothing.
        `chapter_page_size` is how a provider says which of the two it is.
        """
        languages = frozenset({language})
        page_limit = self.chapter_provider.capabilities.chapter_page_size
        if page_limit is None:
            batch = await self.chapter_provider.get_chapters(
                source_title_id, languages=languages, limit=WHOLE_FEED, offset=0
            )
            return list(batch.items)

        result: List[SourceChapter] = []
        offset = 0
        while offset < WHOLE_FEED:
            batch = await self.chapter_provider.get_chapters(
                source_title_id,
                languages=languages,
                limit=page_limit,
                offset=offset,
            )
            page = batch.items
            result.extend(page)
            if len(page) < page_limit or offset + len(page) >= batch.total:
                break
            offset += len(page)
        return result

    async def _sync_provider_records(
        self,
        source_title_id: str,
        title_id: int,
        chapters: list[SourceChapter],
        supported_languages: tuple[str, ...],
    ) -> None:
        """Mirror provider releases into the source-neutral chapter model."""
        source_key = self.chapter_provider.key
        mapping = (await self.db.execute(
            select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == source_key,
                SourceTitleMapping.source_title_id == source_title_id,
            )
        )).scalar_one_or_none()
        if mapping is None:
            self.db.add(SourceTitleMapping(
                title_id=title_id,
                source_key=source_key,
                source_title_id=source_title_id,
                confirmed=True,
            ))

        logical_rows = (await self.db.execute(
            select(LogicalChapter).where(LogicalChapter.title_id == title_id)
        )).scalars().all()
        known_numbers = {row.chapter_number for row in logical_rows}

        accepted = [
            chapter for chapter in chapters
            if chapter.pages_count or chapter.external_url
        ]
        missing: dict[str, dict] = {}
        for chapter in accepted:
            if chapter.chapter_number in known_numbers:
                continue
            missing.setdefault(chapter.chapter_number, {
                "title_id": title_id,
                "chapter_number": chapter.chapter_number,
                "volume_number": chapter.volume_number or "",
            })
        lost = await _insert_ignoring_duplicates(
            self.db, LogicalChapter, list(missing.values())
        )
        if lost:
            # Not a failure -- the re-select below picks the rows up. It is the
            # only place the race is visible from outside.
            logger.info(
                "title_id=%s: %s logical chapters were written by a "
                "concurrent sync", title_id, lost,
            )

        # A re-select rather than the dict above: every release below needs an
        # id, ON CONFLICT does not hand one back, and a row written by a Core
        # insert never enters the session's identity map at all.
        logical_by_key = {row.chapter_number: row for row in (await self.db.execute(
            select(LogicalChapter).where(LogicalChapter.title_id == title_id)
        )).scalars()}

        for chapter in accepted:
            logical = logical_by_key[chapter.chapter_number]
            if not logical.volume_number and chapter.volume_number:
                # Volume is an attribute now, so the first source that reports
                # one wins; a source that omits it never blanks it back out.
                # Unconditional, so that a volume dropped by DO NOTHING -- the
                # row went to a sync that did not know it -- lands on the retry.
                logical.volume_number = chapter.volume_number

        legacy_rows = (await self.db.execute(
            select(Chapter).where(Chapter.title_id == title_id)
        )).scalars().all()
        legacy_by_source_id = {row.mangadex_id: row for row in legacy_rows}
        # Every release this source holds under this title, whichever of its
        # logical chapters it hangs from: those are the rows the unpublish pass
        # at the bottom answers for. A join rather than a list of ids -- the
        # same rows without an IN over several thousand values.
        release_rows = (await self.db.execute(
            select(SourceRelease)
            .join(LogicalChapter,
                  LogicalChapter.id == SourceRelease.logical_chapter_id)
            .where(SourceRelease.source_key == source_key,
                   LogicalChapter.title_id == title_id)
        )).scalars().all()
        releases_by_source_id = {
            row.source_chapter_id: row for row in release_rows
        }
        # Rows this source already holds under a different title. The read above
        # cannot see them, so they get inserted again and
        # uq_source_release_identity refuses -- refusing for the whole statement.
        strays = [
            chapter.source_id for chapter in accepted
            if chapter.source_id not in releases_by_source_id
        ]
        for chunk in _chunks(strays):
            for row in (await self.db.execute(
                select(SourceRelease).where(
                    SourceRelease.source_key == source_key,
                    SourceRelease.source_chapter_id.in_(chunk),
                )
            )).scalars():
                logger.warning(
                    "release %s/%s moves to title_id=%s off logical chapter %s",
                    source_key, row.source_chapter_id, title_id,
                    row.logical_chapter_id,
                )
                releases_by_source_id[row.source_chapter_id] = row
        seen_source_ids: set[str] = set()
        new_releases: dict[str, dict] = {}

        for chapter in accepted:
            seen_source_ids.add(chapter.source_id)
            logical = logical_by_key[chapter.chapter_number]
            legacy = legacy_by_source_id.get(chapter.source_id)
            if legacy is not None:
                legacy.logical_chapter_id = logical.id

            release = releases_by_source_id.get(chapter.source_id)
            if release is None:
                # Every key on every row: values() takes its column list from
                # the first dict, so a key missing from one of them is silent
                # corruption rather than an error.
                new_releases[chapter.source_id] = {
                    "logical_chapter_id": logical.id,
                    "source_key": source_key,
                    "source_chapter_id": chapter.source_id,
                    "language": chapter.language,
                    "translator": chapter.translator,
                    "name": chapter.title,
                    "pages_count": chapter.pages_count,
                    "content_hash": chapter.content_hash,
                    "external_url": chapter.external_url,
                    "published_at": chapter.published_at,
                    "is_available": True,
                    "legacy_chapter_id": legacy.id if legacy is not None else None,
                }
                continue

            release.logical_chapter_id = logical.id
            release.language = chapter.language
            release.translator = chapter.translator
            release.name = chapter.title
            release.pages_count = chapter.pages_count
            release.content_hash = chapter.content_hash
            release.external_url = chapter.external_url
            # A source that omits dates for part of its history must not erase
            # a timestamp obtained on an earlier refresh.
            if chapter.published_at is not None:
                release.published_at = chapter.published_at
            release.is_available = True
            if legacy is not None:
                release.legacy_chapter_id = legacy.id

        lost_releases = await _insert_ignoring_duplicates(
            self.db, SourceRelease, list(new_releases.values())
        )
        if lost_releases:
            logger.info(
                "title_id=%s source=%s: %s releases were written by a "
                "concurrent sync", title_id, source_key, lost_releases,
            )

        for release in release_rows:
            if (
                release.language in supported_languages
                and release.source_chapter_id not in seen_source_ids
            ):
                release.is_available = False

    async def sync_chapters(self, source_title_id: str, title_id: int) -> int:
        """Синхронизировать доступные переводы глав поддерживаемых языков.

        MangaDex выдаёт отдельный chapter id для каждого перевода. Поэтому
        одинаковый номер главы на разных языках — это разные записи, а несколько
        релизов одного номера на одном языке считаются альтернативными версиями.
        """
        supported_languages = ("ru", "en", "ja", "ko", "zh")
        language_results = await asyncio.gather(*(
            self._fetch_all_chapters(source_title_id, language)
            for language in supported_languages
        ))
        chapters_data = [chapter for result in language_results for chapter in result]

        count = 0
        # Один релиз на (том, номер, язык). Это сохраняет переводы разных языков,
        # но не засоряет UI альтернативами от нескольких scanlation-групп.
        existing_rows = await self.db.execute(
            select(Chapter).where(Chapter.title_id == title_id)
        )
        existing_chapters = existing_rows.scalars().all()
        existing_by_key: dict = {
            (ch.volume_number, ch.chapter_number, ch.language): ch
            for ch in existing_chapters
        }
        existing_by_mangadex_id = {ch.mangadex_id: ch for ch in existing_chapters}
        chapter_numbers_by_language: dict[str, set[str]] = {}
        seen = set()  # (volume_number, chapter_number, translated_language)

        for source_chapter in chapters_data:
            source_chapter_id = source_chapter.source_id

            # Licensed chapters often have no provider pages but do provide a
            # publisher URL (for example MangaPlus). Preserve those entries so
            # they can be opened externally. Truly unavailable placeholders are
            # still omitted.
            external_url = source_chapter.external_url
            if not source_chapter.pages_count and not external_url:
                continue

            translated_language = source_chapter.language
            key = (
                source_chapter.volume_number,
                source_chapter.chapter_number,
                translated_language,
            )
            if key in seen:
                continue
            seen.add(key)
            chapter_numbers_by_language.setdefault(translated_language, set()).add(key[1])

            # Глава с таким номером уже есть в БД — оставляем её, обновляя название
            existing_chapter = existing_by_key.get(key)
            if existing_chapter:
                chapter_name_attr = source_chapter.title
                if existing_chapter and chapter_name_attr and existing_chapter.name != chapter_name_attr:
                    existing_chapter.name = chapter_name_attr
                if existing_chapter:
                    existing_chapter.pages_count = source_chapter.pages_count
                    existing_chapter.external_url = external_url
                continue

            chapter = existing_by_mangadex_id.get(source_chapter_id)

            chapter_name = source_chapter.title

            if chapter:
                # Обновляем название, если оно появилось/изменилось
                if chapter_name and chapter.name != chapter_name:
                    chapter.name = chapter_name
                chapter.pages_count = source_chapter.pages_count
                chapter.external_url = external_url
                continue  # Уже синхронизирован

            chapter = Chapter(
                mangadex_id=source_chapter_id,
                title_id=title_id,
                chapter_number=source_chapter.chapter_number,
                name=chapter_name,
                volume_number=source_chapter.volume_number,
                translator=source_chapter.translator,
                language=translated_language,
                pages_count=source_chapter.pages_count,
                hash=source_chapter.content_hash,
                external_url=external_url,
            )
            self.db.add(chapter)
            count += 1

        # The feed pages above are authoritative for supported languages.
        # Remove vanished releases so notification badges cannot retain chapters
        # that MangaDex has deleted. Read history is unaffected: it is recorded
        # against the logical chapter, which outlives any one source's row.
        stale_ids = [
            chapter.id
            for chapter in existing_chapters
            if chapter.language in supported_languages
            and (chapter.volume_number, chapter.chapter_number, chapter.language) not in seen
        ]
        if stale_ids:
            await self.db.execute(delete(Chapter).where(Chapter.id.in_(stale_ids)))

        title_result = await self.db.execute(select(Title).where(Title.id == title_id))
        title = title_result.scalar_one_or_none()
        if title is not None:
            title.chapter_counts_by_language = {
                language: len(numbers)
                for language, numbers in sorted(chapter_numbers_by_language.items())
            }
        await self._sync_provider_records(
            source_title_id,
            title_id,
            chapters_data,
            supported_languages,
        )
        await self.db.commit()
        logger.info(f"Synced {count} chapters for title_id={title_id}")
        return count

    async def sync_title_chapters(self, title_id: int, source_key: str | None = None) -> int:
        """Synchronize a local title through the active chapter provider."""
        provider = (
            chapter_provider_registry.get(source_key)
            if source_key is not None
            else self.chapter_provider
        )
        mapping = await self.db.scalar(
            select(SourceTitleMapping).where(
                SourceTitleMapping.title_id == title_id,
                SourceTitleMapping.source_key == provider.key,
            )
        )
        if mapping is None:
            raise LookupError(
                f"Title {title_id} is not mapped to provider {provider.key!r}"
            )
        # When this source was last asked about this title -- one clock, wound by
        # all four paths that ask: a page view, the feed walker, the sweep, and an
        # operator. A sweep that orders by it is then told what the feed did
        # without the feed having to tell it.
        #
        # Set before the dispatch and carried by the commit the branches below
        # make, rather than written afterwards in a commit of its own. Every
        # caller rolls back before handling a failure, so a source that did not
        # answer leaves no mark -- which is what keeps this the same thing the
        # reader's "refresh pending" flag already reads it as.
        mapping.chapters_refreshed_at = datetime.now(timezone.utc)
        # And the cooldown the feed or the sweep armed is over, because the
        # thing it was evidence about has just been disproved. Cleared on the
        # same terms as the stamp above -- before the dispatch, carried by the
        # same commit, taken back by the same rollback -- so a source that
        # did not answer cannot clear its own cooldown.
        #
        # Without this, a mapping either pass had cooled off stayed invisible
        # to both of them for the rest of the week even after a reader opened
        # the title and refreshed it by hand: `chapter_refresh` does not read
        # this column, so it is the one path that could put the row right and
        # the one path that was not telling anybody.
        mapping.chapter_refresh_failed_at = None
        worker = self if provider is self.chapter_provider else SyncService(self.db, chapter_provider=provider)
        if provider.key != "mangadex":
            return await worker.sync_provider_releases(mapping.source_title_id, title_id)
        return await worker.sync_chapters(mapping.source_title_id, title_id)

    async def sync_provider_releases(self, source_title_id: str, title_id: int) -> int:
        """Sync an extra provider without writing its IDs into legacy MangaDex rows."""
        languages = tuple(sorted(self.chapter_provider.capabilities.supported_languages))
        language_results = await asyncio.gather(*(
            self._fetch_all_chapters(source_title_id, language)
            for language in languages
        ))
        chapters = [chapter for result in language_results for chapter in result]
        await self._sync_provider_records(source_title_id, title_id, chapters, languages)
        await self.db.commit()
        return len({
            chapter.source_id
            for chapter in chapters
            if chapter.pages_count or chapter.external_url
        })

    async def sync_popular(self, limit: int = 100) -> int:
        """Синхронизировать популярные тайтлы"""
        data = await mangadex_service.get_top_manga(limit=limit)
        manga_list = data.get("data", [])
        count = 0

        count = await self._sync_manga_batch(manga_list)

        logger.info(f"Synced {count} popular titles")
        return count

    async def sync_recent(self, limit: int = 100) -> int:
        """Синхронизировать новые тайтлы"""
        data = await mangadex_service.get_recent_manga(limit=limit)
        manga_list = data.get("data", [])
        count = 0

        count = await self._sync_manga_batch(manga_list)

        logger.info(f"Synced {count} recent titles")
        return count

    async def sync_full_catalog(self, limit_per_page: int = 100, max_pages: int | None = None) -> int:
        """Синхронизировать весь доступный каталог MangaDex по страницам.

        Используем createdAtSince как keyset-курсор, а offset — только для записей
        с одинаковой временной меткой. Оба пути ограничены, поэтому повреждённый
        ответ или не продвигающийся курсор не могут создать бесконечный цикл.
        """
        total_synced = 0
        pages_processed = 0
        empty_page_retries = 2
        offset = 0
        created_at_cursor: str | None = None
        last_successful_created_at: str | None = None
        seen_ids: set[str] = set()

        while True:
            if max_pages is not None and pages_processed >= max_pages:
                break

            try:
                data = await mangadex_service.get_manga_list(
                    limit=limit_per_page,
                    offset=offset,
                    order={"createdAt": "asc"},
                    created_at_since=created_at_cursor,
                    content_rating=["safe"],
                    use_cache=False,
                    include_cover_gallery=True,
                )
            except (httpx.HTTPStatusError, RetryError) as exc:
                current_exc = exc
                if isinstance(exc, RetryError):
                    last_attempt = getattr(exc, "last_attempt", None)
                    if last_attempt is not None:
                        current_exc = last_attempt.exception()

                if isinstance(current_exc, httpx.HTTPStatusError):
                    response = current_exc.response
                    if response is not None and response.status_code == 400:
                        if last_successful_created_at:
                            if created_at_cursor == last_successful_created_at:
                                logger.warning(
                                    "MangaDex createdAtSince cursor did not advance at offset=%s; stopping sync. "
                                    "Cursor=%s",
                                    offset,
                                    created_at_cursor,
                                )
                                break

                            logger.warning(
                                "MangaDex offset limit reached at offset=%s; switching to createdAtSince=%s",
                                offset,
                                last_successful_created_at,
                            )
                            created_at_cursor = self._normalize_created_at_for_mangadex(last_successful_created_at)
                            offset = 0
                            continue
                        logger.warning(
                            "MangaDex returned 400 for offset=%s and no last_created_at available; stopping sync",
                            offset,
                        )
                        break
                raise

            manga_list = data.get("data", [])
            if not manga_list:
                if empty_page_retries > 0:
                    empty_page_retries -= 1
                    logger.warning(
                        "Received empty page from MangaDex for offset=%s createdAtSince=%s. "
                        "Retrying shortly (%s retries left)",
                        offset,
                        created_at_cursor,
                        empty_page_retries,
                    )
                    await asyncio.sleep(1)
                    continue
                logger.warning(
                    "MangaDex returned empty page for offset=%s createdAtSince=%s after retries; stopping sync",
                    offset,
                    created_at_cursor,
                )
                break

            empty_page_retries = 2
            unseen_manga = []
            for manga_data in manga_list:
                manga_id = manga_data.get("id")
                if not manga_id or manga_id in seen_ids:
                    continue
                seen_ids.add(manga_id)
                unseen_manga.append(manga_data)

            total_synced += await self._sync_manga_batch(unseen_manga)

            pages_processed += 1
            if len(manga_list) < limit_per_page:
                break

            last_manga = manga_list[-1]
            last_created_at = last_manga.get("attributes", {}).get("createdAt")
            if not last_created_at:
                break

            normalized_last_created_at = self._normalize_created_at_for_mangadex(last_created_at)
            if normalized_last_created_at is None:
                break

            if created_at_cursor is not None and normalized_last_created_at == created_at_cursor:
                # createdAtSince is inclusive. Move through timestamp ties with a
                # bounded offset instead of looping forever on the same page.
                offset += len(manga_list)
                if offset >= 10_000:
                    logger.warning("Too many MangaDex items share cursor %s; stopping safely", created_at_cursor)
                    break
                continue

            last_successful_created_at = normalized_last_created_at
            created_at_cursor = normalized_last_created_at
            offset = 0

        logger.info(f"Synced full catalog: {total_synced} titles")
        return total_synced


def catalog_snapshot(manga_data: Dict[str, Any]) -> Dict[str, Any]:
    """One MangaDex work in the shape the candidate queue stores.

    Built from the extractors `sync_manga` uses rather than from a second
    reading of the same payload: the day the two disagreed about which
    language wins the title, a work would be imported under one name and
    refreshed under another, and nothing would say which was wrong.

    `authors` stays a list of plain names because that is what the catalogue
    matcher compares; the roles MangaDex does give ride alongside in
    `credits`, which is the only source of them today.
    """
    extracted = SyncService._extract_title(manga_data)
    relationships = manga_data.get("relationships", []) or []
    credits = SyncService._extract_authors(relationships)
    localized_titles = extracted["localized_titles"] or {}
    # The same preference order `_extract_title` used to pick the primary
    # name, so that `language` names the language that name is written in.
    language = next(
        (code for code in ("ru", "en") if localized_titles.get(code)),
        next(iter(localized_titles), "en"),
    )
    return {
        "title": extracted["title"],
        "language": language,
        "localized_title": extracted["title"],
        "alt_titles": extracted["alt_titles"],
        "description": extracted["description"] or None,
        "cover_image": SyncService._extract_cover_url(manga_data, relationships) or None,
        "status": extracted["status"],
        "content_rating": extracted["content_rating"],
        "is_adult": extracted["is_adult"],
        "genres": extracted["genre_names"],
        "authors": [credit["name"] for credit in credits],
        "external_title_id": extracted["mangadex_id"],
        "localized_titles": localized_titles,
        "languages": extracted["available_chapter_languages"] or [language],
        "type": extracted["type"],
        "year": extracted["year"],
        "chapter_count_hint": extracted["chapter_count_hint"],
        "credits": credits,
    }
