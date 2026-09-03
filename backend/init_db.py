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
            "ALTER TABLE chapters ADD COLUMN IF NOT EXISTS "
            "logical_chapter_id INTEGER REFERENCES logical_chapters(id) ON DELETE SET NULL"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_chapters_logical_chapter_id "
            "ON chapters (logical_chapter_id)"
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
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS relations_refreshed_at TIMESTAMPTZ"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "chapter_counts_by_language JSON NOT NULL DEFAULT '{}'::json"
        ))
        await conn.execute(text(
            "ALTER TABLE user_library ADD COLUMN IF NOT EXISTS "
            "reading_language VARCHAR NOT NULL DEFAULT 'ru'"
        ))
        await conn.execute(text(
            "ALTER TABLE user_library ADD COLUMN IF NOT EXISTS awareness_frontier VARCHAR"
        ))
        await conn.execute(text(
            "ALTER TABLE user_library ADD COLUMN IF NOT EXISTS "
            "awareness_initialized BOOLEAN NOT NULL DEFAULT false"
        ))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS title_relations (
                id SERIAL PRIMARY KEY,
                title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
                related_mangadex_id VARCHAR NOT NULL,
                relation_type VARCHAR NOT NULL,
                CONSTRAINT uq_title_relation UNIQUE (title_id, related_mangadex_id, relation_type)
            )
        """))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_title_relations_title_id ON title_relations (title_id)"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_title_relations_related_mangadex_id ON title_relations (related_mangadex_id)"))
        await conn.execute(text(
            "ALTER TABLE title_relations ADD COLUMN IF NOT EXISTS "
            "target_unavailable BOOLEAN NOT NULL DEFAULT false"
        ))
        await conn.execute(text("ALTER TABLE comments ALTER COLUMN title_id DROP NOT NULL"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS chapter_id INTEGER REFERENCES chapters(id) ON DELETE CASCADE"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS dislikes_count INTEGER NOT NULL DEFAULT 0"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS is_spoiler BOOLEAN NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS edited_at TIMESTAMPTZ"))
        await conn.execute(text("""
            INSERT INTO source_title_mappings (title_id, source_key, source_title_id, confirmed)
            SELECT id, 'mangadex', mangadex_id, true
            FROM titles
            ON CONFLICT (source_key, source_title_id) DO NOTHING
        """))
        await conn.execute(text("""
            INSERT INTO logical_chapters (title_id, volume_number, chapter_number)
            SELECT DISTINCT title_id, COALESCE(volume_number, ''), chapter_number
            FROM chapters
            ON CONFLICT (title_id, volume_number, chapter_number) DO NOTHING
        """))
        await conn.execute(text("""
            UPDATE chapters AS chapter
            SET logical_chapter_id = logical.id
            FROM logical_chapters AS logical
            WHERE chapter.logical_chapter_id IS NULL
              AND logical.title_id = chapter.title_id
              AND logical.volume_number = COALESCE(chapter.volume_number, '')
              AND logical.chapter_number = chapter.chapter_number
        """))
        await conn.execute(text("""
            INSERT INTO source_releases (
                logical_chapter_id, source_key, source_chapter_id, language,
                translator, name, pages_count, content_hash, external_url,
                is_available, legacy_chapter_id
            )
            SELECT
                chapter.logical_chapter_id, 'mangadex', chapter.mangadex_id,
                chapter.language, chapter.translator, chapter.name,
                COALESCE(chapter.pages_count, 0), chapter.hash,
                chapter.external_url, true, chapter.id
            FROM chapters AS chapter
            WHERE chapter.logical_chapter_id IS NOT NULL
            ON CONFLICT (source_key, source_chapter_id) DO NOTHING
        """))
        await conn.execute(text("""
            DO $$ BEGIN
                ALTER TABLE comments ADD CONSTRAINT ck_comment_exactly_one_target
                CHECK ((title_id IS NOT NULL AND chapter_id IS NULL)
                    OR (title_id IS NULL AND chapter_id IS NOT NULL));
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """))
        await conn.execute(text("""
            DO $$ BEGIN
                ALTER TABLE comment_reactions ADD CONSTRAINT ck_comment_reaction_value
                CHECK (value IN (-1, 1));
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """))
        await conn.execute(text("""
            DELETE FROM user_ratings AS older
            USING user_ratings AS newer
            WHERE older.user_id = newer.user_id
              AND older.title_id = newer.title_id
              AND older.id < newer.id
        """))
        await conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_user_rating
            ON user_ratings (user_id, title_id)
        """))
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
