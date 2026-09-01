"""Создание таблиц и заполнение БД начальными данными"""
import asyncio
import logging

from sqlalchemy import select, text

from app.database.session import engine, async_session
from app.models.models import Base, Genre

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def create_tables():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # create_all does not add columns to an existing Docker volume. Keep the
        # lightweight development startup compatible with pre-migration data.
        await conn.execute(text(
            "ALTER TABLE chapters ADD COLUMN IF NOT EXISTS external_url VARCHAR"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "localized_titles JSON NOT NULL DEFAULT '{}'::json"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "available_chapter_languages JSON NOT NULL DEFAULT '[]'::json"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS chapter_count_hint INTEGER"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "chapter_counts_by_language JSON NOT NULL DEFAULT '{}'::json"
        ))
        # Preserve already downloaded chapters when introducing aggregate
        # counters: existing Docker volumes should become exact immediately.
        await conn.execute(text("""
            UPDATE titles AS title
            SET chapter_counts_by_language = aggregates.counts_by_language
            FROM (
                SELECT title_id, json_object_agg(language, chapter_count) AS counts_by_language
                FROM (
                    SELECT title_id, language, COUNT(DISTINCT chapter_number)::integer AS chapter_count
                    FROM chapters
                    GROUP BY title_id, language
                ) AS language_counts
                GROUP BY title_id
            ) AS aggregates
            WHERE title.id = aggregates.title_id
              AND title.chapter_counts_by_language::jsonb = '{}'::jsonb
        """))
    logger.info("Таблицы созданы")


async def seed_genres():
    """Базовые жанры"""
    genres_data = [
        ("Экшен", "action"), ("Приключения", "adventure"), ("Комедия", "comedy"),
        ("Драма", "drama"), ("Фэнтези", "fantasy"), ("Ужасы", "horror"),
        ("Романтика", "romance"), ("Фантастика", "sci-fi"), ("Повседневность", "slice-of-life"),
        ("Спорт", "sports"), ("Триллер", "thriller"), ("Детектив", "mystery"),
        ("Психология", "psychological"), ("Сверхъестественное", "supernatural"),
        ("История", "historical"), ("Боевые искусства", "martial-arts"),
        ("Школьная жизнь", "school-life"), ("Исекай", "isekai"),
        ("Реинкарнация", "reincarnation"), ("Магия", "magic"),
        ("Игра", "game"), ("Гарем", "harem"),
        ("Сёнэн", "shounen"), ("Сёдзё", "shoujo"), ("Сэйнэн", "seinen"), ("Дзёсэй", "josei"),
    ]

    async with async_session() as db:
        for name, slug in genres_data:
            result = await db.execute(select(Genre).where(Genre.slug == slug))
            if result.scalar_one_or_none() is None:
                db.add(Genre(name=name, slug=slug))
        await db.commit()
    logger.info(f"Добавлено жанров: {len(genres_data)}")


async def main():
    await create_tables()
    await seed_genres()
    logger.info("Инициализация завершена!")


if __name__ == "__main__":
    asyncio.run(main())
