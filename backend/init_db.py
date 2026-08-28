"""Создание таблиц и заполнение БД начальными данными"""
import asyncio
import logging

from sqlalchemy import select

from app.database.session import engine, async_session
from app.models.models import Base, Genre, Title, Author
from app.services.sync_service import SyncService

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def create_tables():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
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


async def seed_from_mangadex():
    """Первичное наполнение каталога из MangaDex (только если БД пуста)"""
    async with async_session() as db:
        result = await db.execute(select(Title).limit(1))
        if result.scalar_one_or_none() is not None:
            logger.info("Тайтлы уже есть — синхронизация пропущена")
            return

        sync = SyncService(db)
        count = await sync.sync_full_catalog(limit_per_page=100, max_pages=50)
        logger.info(f"Синхронизировано тайтлов из MangaDex при старте: {count}")


async def main():
    await create_tables()
    await seed_genres()
    await seed_from_mangadex()
    logger.info("Инициализация завершена!")


if __name__ == "__main__":
    asyncio.run(main())
