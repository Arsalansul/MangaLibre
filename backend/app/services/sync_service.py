import logging
from typing import Dict, Any, List
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.models import Title, Chapter, Genre, Author, TitleGenre, TitleAuthor
from app.services.mangadex_service import mangadex_service

logger = logging.getLogger(__name__)


class SyncService:
    """Синхронизация данных из MangaDex в локальную БД"""

    def __init__(self, db: AsyncSession):
        self.db = db

    def _extract_title(self, manga_data: Dict[str, Any]) -> Dict[str, Any]:
        """Извлечь данные тайтла из ответа MangaDex"""
        attributes = manga_data.get("attributes", {})

        # Title: prefer ru, then en, then first available
        title_dict = attributes.get("title", {})
        title = title_dict.get("ru") or title_dict.get("en") or ""
        if not title and title_dict:
            title = list(title_dict.values())[0]

        # Alt titles
        alt_titles_raw = attributes.get("altTitles", [])
        alt_titles = []
        for alt in alt_titles_raw:
            for lang, val in alt.items():
                alt_titles.append(val)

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
        content_rating = attributes.get("contentRating", "safe")
        is_adult = content_rating in ["pornographic", "erotica"]

        # Type
        manga_type = attributes.get("originalLanguage", "")
        type_map = {
            "ko": "manhwa",
            "ja": "manga",
            "zh": "manhua",
        }
        title_type = type_map.get(manga_type, "manga")

        return {
            "mangadex_id": manga_data.get("id"),
            "title": title,
            "alt_titles": alt_titles,
            "description": description,
            "status": status_map.get(status, "ongoing"),
            "type": title_type,
            "year": year,
            "is_adult": is_adult,
            "genre_names": genre_names,
        }

    def _extract_cover_url(self, manga_data: Dict[str, Any], relationships: List[Dict]) -> str:
        """Построить URL обложки из relationships"""
        for rel in relationships:
            if rel.get("type") == "cover_art":
                file_name = rel.get("attributes", {}).get("fileName")
                manga_id = manga_data.get("id")
                if file_name and manga_id:
                    return f"https://uploads.mangadex.org/covers/{manga_id}/{file_name}.256.jpg"
        return ""

    def _extract_authors(self, relationships: List[Dict]) -> List[Dict[str, str]]:
        """Извлечь авторов и художников из relationships"""
        authors = []
        for rel in relationships:
            if rel.get("type") in ("author", "artist"):
                name = rel.get("attributes", {}).get("name")
                role = rel.get("type")  # "author" or "artist"
                if name:
                    authors.append({"name": name, "role": role})
        return authors

    async def _get_or_create_genre(self, name: str) -> int:
        slug = name.lower().replace(" ", "-").replace("/", "-")
        result = await self.db.execute(select(Genre).where(Genre.slug == slug))
        genre = result.scalar_one_or_none()
        if genre:
            return genre.id

        genre = Genre(name=name, slug=slug)
        self.db.add(genre)
        await self.db.flush()
        return genre.id

    async def sync_manga(self, manga_data: Dict[str, Any]) -> Title:
        """Синхронизировать один тайтл из MangaDex"""
        extracted = self._extract_title(manga_data)
        relationships = manga_data.get("relationships", [])
        cover_url = self._extract_cover_url(manga_data, relationships)
        authors = self._extract_authors(relationships)

        mangadex_id = extracted.pop("mangadex_id")
        genre_names = extracted.pop("genre_names")

        # Upsert title
        result = await self.db.execute(select(Title).where(Title.mangadex_id == mangadex_id))
        title = result.scalar_one_or_none()

        if title:
            for key, val in extracted.items():
                setattr(title, key, val)
            if cover_url:
                title.cover_image = cover_url
        else:
            title = Title(
                mangadex_id=mangadex_id,
                cover_image=cover_url,
                **extracted,
            )
            self.db.add(title)

        await self.db.flush()

        # Sync genres
        for genre_name in genre_names:
            genre_id = await self._get_or_create_genre(genre_name)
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

        await self.db.commit()
        await self.db.refresh(title)
        logger.info(f"Synced title: {title.title} (id={title.id})")
        return title

    async def sync_chapters(self, manga_id: str, title_id: int) -> int:
        """Синхронизировать главы тайтла (сначала ru, фолбэк на en)"""
        data = await mangadex_service.get_chapters(
            manga_id,
            translated_language=["ru"],
            order={"chapter": "asc"},
            limit=500,
        )

        chapters_data = data.get("data", [])

        # Если русских глав нет — пробуем английские
        if not chapters_data:
            data = await mangadex_service.get_chapters(
                manga_id,
                translated_language=["en"],
                order={"chapter": "asc"},
                limit=500,
            )
            chapters_data = data.get("data", [])

        count = 0
        # Уже существующие главы тайтла: (volume, chapter) → mangadex_id.
        # Используем, чтобы не создавать дубликаты при повторной синхронизации
        # (на MangaDex несколько групп переводят одну и ту же главу).
        existing_rows = await self.db.execute(
            select(Chapter).where(Chapter.title_id == title_id)
        )
        existing_by_key: dict = {
            (ch.volume_number, ch.chapter_number): ch.mangadex_id
            for ch in existing_rows.scalars().all()
        }
        seen = set()  # (volume_number, chapter_number) в текущем ответе MangaDex

        for ch_data in chapters_data:
            attributes = ch_data.get("attributes", {})
            mangadex_ch_id = ch_data.get("id")

            # Главы с внешними ссылками (webnovel, tappytoon и т.п.) не имеют
            # страниц на MangaDex — такие главы нельзя открыть в читалке.
            if not attributes.get("pages"):
                continue

            key = (attributes.get("volume"), attributes.get("chapter") or "0")
            if key in seen:
                continue
            seen.add(key)

            # Глава с таким номером уже есть в БД — оставляем её, обновляя название
            existing_mangadex_id = existing_by_key.get(key)
            if existing_mangadex_id:
                existing_result = await self.db.execute(
                    select(Chapter).where(Chapter.mangadex_id == existing_mangadex_id)
                )
                existing_chapter = existing_result.scalar_one_or_none()
                chapter_name_attr = attributes.get("title") or None
                if existing_chapter and chapter_name_attr and existing_chapter.name != chapter_name_attr:
                    existing_chapter.name = chapter_name_attr
                continue

            result = await self.db.execute(
                select(Chapter).where(Chapter.mangadex_id == mangadex_ch_id)
            )
            chapter = result.scalar_one_or_none()

            chapter_name = attributes.get("title") or None

            if chapter:
                # Обновляем название, если оно появилось/изменилось
                if chapter_name and chapter.name != chapter_name:
                    chapter.name = chapter_name
                continue  # Уже синхронизирован

            # Extract translator from relationships
            translator = None
            for rel in ch_data.get("relationships", []):
                if rel.get("type") == "scanlation_group":
                    translator = rel.get("attributes", {}).get("name")
                    break

            chapter = Chapter(
                mangadex_id=mangadex_ch_id,
                title_id=title_id,
                chapter_number=attributes.get("chapter") or "0",
                name=chapter_name,
                volume_number=attributes.get("volume"),
                translator=translator,
                language=attributes.get("translatedLanguage", "ru"),
                pages_count=attributes.get("pages", 0),
                hash=attributes.get("hash"),
            )
            self.db.add(chapter)
            count += 1

        await self.db.commit()
        logger.info(f"Synced {count} chapters for title_id={title_id}")
        return count

    async def sync_popular(self, limit: int = 100) -> int:
        """Синхронизировать популярные тайтлы"""
        data = await mangadex_service.get_top_manga(limit=limit)
        manga_list = data.get("data", [])
        count = 0

        for manga_data in manga_list:
            try:
                await self.sync_manga(manga_data)
                count += 1
            except Exception as e:
                logger.error(f"Error syncing manga {manga_data.get('id')}: {e}")

        logger.info(f"Synced {count} popular titles")
        return count

    async def sync_recent(self, limit: int = 100) -> int:
        """Синхронизировать новые тайтлы"""
        data = await mangadex_service.get_recent_manga(limit=limit)
        manga_list = data.get("data", [])
        count = 0

        for manga_data in manga_list:
            try:
                await self.sync_manga(manga_data)
                count += 1
            except Exception as e:
                logger.error(f"Error syncing manga {manga_data.get('id')}: {e}")

        logger.info(f"Synced {count} recent titles")
        return count
