"""Создание таблиц и заполнение БД начальными данными.

This is the schema authority for the project, not alembic. The backend
container runs it on every start (see the CMD in backend/Dockerfile and the
production command in docker-compose.prod.yml), so everything here has to be
safe to run again on a database that already has the change: `create_all()`
skips tables that exist, and each statement below is written with
`IF NOT EXISTS`, a `WHERE` that matches only unconverted rows, or both.

Migrations stopped at revision d47b1c9e3f28 and the revision files are kept as
history only; backend/alembic/env.py refuses to run and explains why.
"""
import asyncio
import logging

from sqlalchemy import select, text, update

from app.database.session import engine, async_session
from app.models.models import Base, Genre, GenreAlias
from app.services.genre_vocabulary import CANON, alias_key, iter_aliases
from app.services.title_index import NAME_KEY_VERSION
from app.services.avatar_frames import seed_avatar_frames

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# These statements only rename the original editorial package names. Operators
# may later manage the rows directly, so any customized name must survive
# repeated startup initialization unchanged.
BACKFILL_LIBRA_PACKAGE_NAMES = (
    """
        UPDATE libra_packages
        SET name_ru = 'Пакет 300 Либр', name_en = '300 Libra bundle'
        WHERE slug = 'folio'
          AND name_ru = 'Первый том'
          AND name_en = 'First volume'
    """,
    """
        UPDATE libra_packages
        SET name_ru = 'Пакет 800 Либр', name_en = '800 Libra bundle'
        WHERE slug = 'shelf'
          AND name_ru = 'Книжная полка'
          AND name_en = 'Bookshelf'
    """,
    """
        UPDATE libra_packages
        SET name_ru = 'Пакет 1 800 Либр', name_en = '1,800 Libra bundle'
        WHERE slug = 'library'
          AND name_ru = 'Личная библиотека'
          AND name_en = 'Personal library'
    """,
)


# Hoisted out of the function so the test suite can run it: every other
# statement here is Postgres-shaped, but this one has to be right the first
# time it meets a real catalogue, and `CURRENT_TIMESTAMP` costs nothing over
# `now()` while making the whole thing executable on SQLite.
BACKFILL_MANGADEX_MAPPINGS = """
    INSERT INTO source_title_mappings
        (title_id, source_key, source_title_id, confirmed, created_at, updated_at)
    SELECT id, 'mangadex', mangadex_id, true, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
    FROM titles
    WHERE mangadex_id IS NOT NULL
      AND mangadex_id NOT LIKE 'local:%'
      AND NOT EXISTS (
            SELECT 1 FROM source_title_mappings AS existing
            WHERE existing.title_id = titles.id
              AND existing.source_key = 'mangadex'
        )
    ON CONFLICT DO NOTHING
"""


BACKFILL_LEGACY_CONTENT_RATINGS = """
    UPDATE titles AS title
    SET content_rating = 'mature', is_adult = false
    WHERE title.content_rating = 'suggestive'
      AND NOT EXISTS (
          SELECT 1 FROM source_title_mappings AS explicit_source
          WHERE explicit_source.title_id = title.id
            AND explicit_source.source_key = 'mwx-hentai2read'
      )
      AND EXISTS (
          SELECT 1 FROM source_title_mappings AS legacy
          WHERE legacy.title_id = title.id
            AND CAST(legacy.metadata_snapshot ->> 'is_adult' AS TEXT) IN ('true', '1')
            AND (legacy.metadata_snapshot ->> 'content_rating') IS NULL
      )
      AND EXISTS (
          SELECT 1
          FROM title_genres AS link
          JOIN genres AS genre ON genre.id = link.genre_id
          WHERE link.title_id = title.id
            AND (
                lower(genre.name) IN ('для взрослых', 'этти', 'сексуальное насилие')
                OR lower(COALESCE(genre.name_ru, '')) IN (
                    'для взрослых', 'этти', 'сексуальное насилие'
                )
                OR lower(COALESCE(genre.name_en, '')) IN (
                    'mature', 'ecchi', 'sexual violence'
                )
            )
      )
      AND NOT EXISTS (
          SELECT 1
          FROM title_genres AS link
          JOIN genres AS genre ON genre.id = link.genre_id
          WHERE link.title_id = title.id
            AND (
                lower(genre.name) IN ('эротика', 'откровенное', 'инцест', 'хентай')
                OR lower(COALESCE(genre.name_ru, '')) IN (
                    'эротика', 'откровенное', 'инцест', 'хентай'
                )
                OR lower(COALESCE(genre.name_en, '')) IN (
                    'erotica', 'smut', 'incest', 'hentai'
                )
            )
      )
      AND NOT EXISTS (
          SELECT 1 FROM source_title_mappings AS classified
          WHERE classified.title_id = title.id
            AND (classified.metadata_snapshot ->> 'content_rating')
                IN ('suggestive', 'explicit')
      )
"""


async def create_tables():
    async with engine.begin() as conn:
        # Includes reading_days on both fresh and existing installations.
        await conn.run_sync(Base.metadata.create_all)
        # create_all handles fresh databases; this explicit, repeatable DDL is
        # the rolling upgrade path for existing production volumes.
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS title_artworks (
                id SERIAL PRIMARY KEY,
                title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
                source_key VARCHAR NOT NULL,
                source_image_id VARCHAR NOT NULL,
                image_url VARCHAR NOT NULL,
                kind VARCHAR NOT NULL DEFAULT 'poster',
                sort_order INTEGER NOT NULL DEFAULT 100,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_title_artwork_source_image
                    UNIQUE (title_id, source_key, source_image_id),
                CONSTRAINT ck_title_artwork_kind CHECK (kind IN ('poster'))
            )
        """))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_title_artworks_title_id ON title_artworks (title_id)"
        ))
        await conn.execute(text("""
            INSERT INTO libra_packages
                (slug, name_ru, name_en, libra_amount, price_kopecks, is_active, sort_order)
            VALUES
                ('folio', 'Пакет 300 Либр', '300 Libra bundle', 300, 9900, true, 10),
                ('shelf', 'Пакет 800 Либр', '800 Libra bundle', 800, 19900, true, 20),
                ('library', 'Пакет 1 800 Либр', '1,800 Libra bundle', 1800, 39900, true, 30)
            ON CONFLICT (slug) DO NOTHING
        """))
        await conn.execute(text(
            "ALTER TABLE libra_packages ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1"
        ))
        await conn.execute(text("""
            DO $$ BEGIN
                ALTER TABLE libra_packages ADD CONSTRAINT ck_libra_package_version_positive
                CHECK (version > 0);
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS libra_package_audits (
                id SERIAL PRIMARY KEY,
                package_slug VARCHAR(48) NOT NULL,
                admin_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
                action VARCHAR(16) NOT NULL,
                before JSON,
                after JSON NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT ck_libra_package_audit_action CHECK (action IN ('create', 'update'))
            )
        """))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_libra_package_audits_package_slug ON libra_package_audits (package_slug)"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_libra_package_audits_admin_id ON libra_package_audits (admin_id)"))
        for statement in BACKFILL_LIBRA_PACKAGE_NAMES:
            await conn.execute(text(statement))
        await conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS active_avatar_frame VARCHAR(48)"
        ))
        await conn.execute(text("ALTER TABLE avatar_frames ADD COLUMN IF NOT EXISTS render_key VARCHAR(48)"))
        await conn.execute(text("ALTER TABLE avatar_frames ADD COLUMN IF NOT EXISTS render_version INTEGER"))
        await conn.execute(text("ALTER TABLE avatar_frames ADD COLUMN IF NOT EXISTS asset_hash VARCHAR(64)"))
        await conn.execute(text("UPDATE avatar_frames SET render_key = slug WHERE render_key IS NULL"))
        await conn.execute(text("UPDATE avatar_frames SET render_version = 1 WHERE render_version IS NULL"))
        await conn.execute(text("ALTER TABLE avatar_frames ALTER COLUMN render_key SET NOT NULL"))
        await conn.execute(text("ALTER TABLE avatar_frames ALTER COLUMN render_version SET DEFAULT 1"))
        await conn.execute(text("ALTER TABLE avatar_frames ALTER COLUMN render_version SET NOT NULL"))
        await conn.execute(text("""
            DO $$ BEGIN
                ALTER TABLE avatar_frames ADD CONSTRAINT ck_avatar_frame_render_version
                CHECK (render_version >= 1);
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """))
        await conn.execute(text("""
            DO $$ BEGIN
                ALTER TABLE avatar_frames ADD CONSTRAINT ck_avatar_frame_renderer_identity
                CHECK (render_key = slug);
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """))
        await conn.execute(text("ALTER TABLE avatar_frames ADD COLUMN IF NOT EXISTS rarity VARCHAR(16)"))
        await conn.execute(text("""
            UPDATE avatar_frames SET rarity = CASE
                WHEN price >= 1500 THEN 'legendary'
                WHEN price >= 800 THEN 'epic'
                WHEN price >= 300 THEN 'rare'
                ELSE 'common'
            END WHERE rarity IS NULL
        """))
        await conn.execute(text("ALTER TABLE avatar_frames ALTER COLUMN rarity SET DEFAULT 'common'"))
        await conn.execute(text("ALTER TABLE avatar_frames ALTER COLUMN rarity SET NOT NULL"))
        await conn.execute(text("""
            DO $$ BEGIN
                ALTER TABLE avatar_frames ADD CONSTRAINT ck_avatar_frame_rarity
                CHECK (rarity IN ('common', 'rare', 'epic', 'legendary'));
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """))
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
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "content_rating VARCHAR NOT NULL DEFAULT 'safe'"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS content_rating_override VARCHAR"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "moderation_status VARCHAR NOT NULL DEFAULT 'public'"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS moderation_reason VARCHAR"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "moderation_evidence JSON NOT NULL DEFAULT '[]'::json"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS moderation_checked_at TIMESTAMPTZ"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "moderation_override BOOLEAN NOT NULL DEFAULT false"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_titles_moderation_status "
            "ON titles (moderation_status)"
        ))
        # Preserve the old restriction on first deploy. The metadata refresh
        # subsequently replaces this conservative value with the richer source
        # rating; treating an unknown old adult flag as explicit would also
        # remove false positives such as seinen titles from the public site.
        await conn.execute(text("""
            UPDATE titles
            SET content_rating = CASE WHEN is_adult THEN 'suggestive' ELSE 'safe' END
            WHERE content_rating NOT IN ('safe', 'mature', 'suggestive', 'explicit')
               OR (content_rating = 'safe' AND is_adult = true)
        """))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS relations_refreshed_at TIMESTAMPTZ"
        ))
        await conn.execute(text("ALTER TABLE titles ADD COLUMN IF NOT EXISTS rating_seed DOUBLE PRECISION"))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS rating_seed_count INTEGER NOT NULL DEFAULT 0"
        ))
        await conn.execute(text("ALTER TABLE titles ADD COLUMN IF NOT EXISTS rating_seed_source VARCHAR"))
        await conn.execute(text("ALTER TABLE titles ADD COLUMN IF NOT EXISTS rating_seed_source_url VARCHAR"))
        await conn.execute(text("ALTER TABLE titles ADD COLUMN IF NOT EXISTS rating_seed_checked_at TIMESTAMPTZ"))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_titles_rating_seed_pending "
            "ON titles (id) WHERE rating_seed_checked_at IS NULL"
        ))
        await conn.execute(text(
            "ALTER TABLE titles ADD COLUMN IF NOT EXISTS "
            "chapter_counts_by_language JSON NOT NULL DEFAULT '{}'::json"
        ))
        await conn.execute(text(
            "ALTER TABLE source_title_mappings ADD COLUMN IF NOT EXISTS metadata_snapshot JSON"
        ))
        await conn.execute(text(
            "ALTER TABLE source_title_mappings ADD COLUMN IF NOT EXISTS metadata_refreshed_at TIMESTAMPTZ"
        ))
        await conn.execute(text(
            "ALTER TABLE source_title_mappings ADD COLUMN IF NOT EXISTS chapter_refresh_error TEXT"
        ))
        await conn.execute(text(
            "ALTER TABLE source_title_mappings ADD COLUMN IF NOT EXISTS chapter_refresh_failed_at TIMESTAMPTZ"
        ))
        await conn.execute(text(
            "ALTER TABLE source_title_mappings ADD COLUMN IF NOT EXISTS chapters_refreshed_at TIMESTAMPTZ"
        ))
        # Existing source ratings cannot be trusted on their own: several
        # explicit works arrived as `safe`.  Quarantine them before uvicorn can
        # serve a single request.  The Python classifier applies the same
        # vocabulary to every later metadata refresh; this is the one-time
        # populated-database bridge.
        await conn.execute(text(r"""
            WITH pending AS MATERIALIZED (
                SELECT id, title, localized_titles, alt_titles, description
                FROM titles
                WHERE moderation_checked_at IS NULL
                  AND moderation_override = false
                  AND content_rating IN ('safe', 'mature')
            ), genre_hit AS (
                SELECT DISTINCT ON (link.title_id) link.title_id,
                    concat_ws(' ', genre.name, genre.name_ru, genre.name_en) AS evidence
                FROM title_genres AS link
                JOIN pending ON pending.id = link.title_id
                JOIN genres AS genre ON genre.id = link.genre_id
                WHERE concat_ws(' ', genre.name, genre.name_ru, genre.name_en)
                    ~* '(^|[^[:alnum:]_])(hentai|хентай|ヘンタイ|porn|porno|pornographic|pornography|порно|порнография|порнографический|порнографическая|erotica|erotic|эротика|эротический|эротическая|smut|incest|инцест)'
            ), source_hit AS (
                SELECT DISTINCT ON (mapping.title_id) mapping.title_id,
                    substring(concat_ws(' ',
                        mapping.metadata_snapshot->>'title',
                        mapping.metadata_snapshot->>'localized_title',
                        mapping.metadata_snapshot->'localized_titles',
                        mapping.metadata_snapshot->'alt_titles',
                        mapping.metadata_snapshot->>'description',
                        mapping.metadata_snapshot->'genres',
                        mapping.metadata_snapshot->'tags'
                    ) from '(hentai|хентай|ヘンタイ|pornographic|pornography|porno|porn|порнографический|порнографическая|порнография|порно|erotica|erotic|эротический|эротическая|эротика|smut|incest|инцест)') AS evidence
                FROM source_title_mappings AS mapping
                JOIN pending ON pending.id = mapping.title_id
                WHERE concat_ws(' ',
                        mapping.metadata_snapshot->>'title',
                        mapping.metadata_snapshot->>'localized_title',
                        mapping.metadata_snapshot->'localized_titles',
                        mapping.metadata_snapshot->'alt_titles',
                        mapping.metadata_snapshot->>'description',
                        mapping.metadata_snapshot->'genres',
                        mapping.metadata_snapshot->'tags'
                    )
                    ~* '(^|[^[:alnum:]_])(hentai|хентай|ヘンタイ|porn|porno|pornographic|pornography|порно|порнография|порнографический|порнографическая|erotica|erotic|эротика|эротический|эротическая|smut|incest|инцест)'
            ), matches AS (
                SELECT pending.id,
                    COALESCE(
                        CASE WHEN lower(concat_ws(' ', pending.title, pending.localized_titles::text, pending.alt_titles::text))
                            ~* '(^|[^[:alnum:]_])(sex|секс)([^[:alnum:]_]|$)'
                            THEN substring(lower(concat_ws(' ', pending.title, pending.localized_titles::text, pending.alt_titles::text)) from '(sex|секс)')
                        END,
                        CASE WHEN lower(concat_ws(' ', pending.title, pending.localized_titles::text, pending.alt_titles::text, pending.description))
                            ~* '(^|[^[:alnum:]_])(hentai|хентай|ヘンタイ|porn|porno|pornographic|pornography|порно|порнография|порнографический|порнографическая|erotica|erotic|эротика|эротический|эротическая|smut|incest|инцест)'
                            THEN substring(lower(concat_ws(' ', pending.title, pending.localized_titles::text, pending.alt_titles::text, pending.description)) from '(hentai|хентай|ヘンタイ|pornographic|pornography|porno|porn|порнографический|порнографическая|порнография|порно|erotica|erotic|эротический|эротическая|эротика|smut|incest|инцест)')
                        END,
                        genre_hit.evidence,
                        source_hit.evidence
                    ) AS evidence
                FROM pending
                LEFT JOIN genre_hit ON genre_hit.title_id = pending.id
                LEFT JOIN source_hit ON source_hit.title_id = pending.id
            )
            UPDATE titles AS title
            SET moderation_status = CASE WHEN matches.evidence IS NULL THEN 'public' ELSE 'quarantined' END,
                moderation_reason = CASE WHEN matches.evidence IS NULL THEN NULL ELSE 'forbidden_metadata' END,
                moderation_evidence = CASE
                    WHEN matches.evidence IS NULL THEN '[]'::json
                    ELSE json_build_array(json_build_object(
                        'field', 'startup_backfill',
                        'term', trim(matches.evidence),
                        'excerpt', trim(matches.evidence)
                    ))
                END,
                moderation_checked_at = CURRENT_TIMESTAMP
            FROM matches
            WHERE matches.id = title.id
        """))
        # The order the sweep draws in, declared alongside the column it reads.
        # Both are also on the model, which is the definition the test database
        # gets -- `create_all` never runs against this one. The partial index
        # empties itself once every mapping has been asked about once.
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_source_title_mappings_unswept "
            "ON source_title_mappings (source_key, id) WHERE chapters_refreshed_at IS NULL"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_source_title_mappings_swept "
            "ON source_title_mappings (source_key, chapters_refreshed_at)"
        ))
        # Manga Geko exposes a `coming_soon` UI card beside real chapters. Old
        # builds treated it as a structural parser failure and permanently
        # stopped the mapping. The adapter now skips that card, so release only
        # mappings stopped for this exact, now-understood shape.
        await conn.execute(text("""
            UPDATE source_title_mappings
            SET chapter_refresh_error = NULL,
                chapter_refresh_failed_at = NULL,
                chapters_refreshed_at = NULL
            WHERE source_key = 'mwx-mangarawclub'
              AND lower(chapter_refresh_error) ~ 'coming[_ -]*soon'
        """))
        # Re-evaluate Manga Geko mappings stopped only because the site had a
        # valid, structurally empty all-chapters page. The adapter can now tell
        # that state from a broken chapter selector.
        await conn.execute(text("""
            UPDATE source_title_mappings
            SET chapter_refresh_error = NULL,
                chapter_refresh_failed_at = NULL,
                chapters_refreshed_at = NULL
            WHERE source_key = 'mwx-mangarawclub'
              AND chapter_refresh_error =
                  'mangarawclub: главы не найдены; возможно, источник требует адаптер'
        """))
        # Some Manga Geko lists contain one corrupt CDN-like row among hundreds
        # of valid numbered chapters. The adapter now discards that row rather
        # than stopping the whole title, so retry mappings stopped by that
        # recognisable label shape.
        await conn.execute(text("""
            UPDATE source_title_mappings
            SET chapter_refresh_error = NULL,
                chapter_refresh_failed_at = NULL,
                chapters_refreshed_at = NULL
            WHERE source_key = 'mwx-mangarawclub'
              AND lower(chapter_refresh_error) ~
                  '^cannot determine actual chapter number: chapters https?:'
        """))
        # Until 2026-09-26 the sweep gave every failure alike a seven-day
        # cooldown on the mapping it happened to draw, including a source
        # answering 5xx to everything it was asked. MangaPDF's origin went
        # down behind Cloudflare and that cost a hundred and forty-four
        # blameless mappings a day; the source would have gone invisible in
        # nine. `source_failures` now decides which failures a mapping can
        # answer for, so release the ones stamped for the site's sake.
        #
        # The date is what makes this run once. Without it the statement
        # matches forever and every container restart would quietly void
        # SWEEP_RETRY_AFTER for the whole table. Never a parked mapping
        # either: that timestamp travels with a verdict a person can see.
        await conn.execute(text("""
            UPDATE source_title_mappings
            SET chapter_refresh_failed_at = NULL
            WHERE chapter_refresh_error IS NULL
              AND chapter_refresh_failed_at IS NOT NULL
              AND chapter_refresh_failed_at < TIMESTAMPTZ '2026-09-27'
        """))
        # Give every MangaDex-sourced title the mapping row it never got.
        # `sync_manga` imported most of this catalogue and wrote the source's
        # id into `titles.mangadex_id`, but never into `source_title_mappings`:
        # MangaDex predates that table and was never moved onto it, so the one
        # source the site was built around is the one source with no mappings
        # at all.
        #
        # Invisible while MangaDex was only ever read through `titles`. It
        # stops being invisible the moment a feed walker treats every source
        # the same way: `sync_title_chapters` raises LookupError without a
        # mapping, the walker's first question ("do we already carry this
        # work?") would need a MangaDex-shaped special case, and on the first
        # pass every entry in the feed would be filed as a new candidate and
        # fetched again -- thousands of requests for works we have had for
        # years.
        #
        # `metadata_snapshot` stays NULL deliberately: `apply_snapshot` reads a
        # missing snapshot as "no opinion was ever recorded" and then only
        # fills fields that are still empty, leaving editorial edits alone.
        # Writing today's MangaDex description in instead would make the next
        # refresh believe it had authored every field it finds. `confirmed` is
        # true because these are not guesses -- the title carries the source's
        # own identifier, which is how it was created.
        await conn.execute(text(BACKFILL_MANGADEX_MAPPINGS))
        await conn.execute(text("""
            UPDATE source_title_mappings SET source_key = 'mwx-mangabuff'
            WHERE source_key = 'mangabuff'
        """))
        await conn.execute(text("""
            UPDATE source_releases SET source_key = 'mwx-mangabuff'
            WHERE source_key = 'mangabuff'
        """))
        # Hentai2Read is an explicit-only catalogue. It is no longer registered
        # as a live provider, but historical mappings remain so titles can be
        # classified before those rows are reviewed or retired.
        await conn.execute(text("""
            UPDATE titles AS title
            SET content_rating = 'explicit', is_adult = true
            FROM source_title_mappings AS mapping
            WHERE mapping.title_id = title.id
              AND mapping.source_key = 'mwx-hentai2read'
              AND title.content_rating <> 'explicit'
        """))
        # Old MWX snapshots collapsed every source's broad `is_mature` signal
        # into `is_adult`. Depending on the parser that meant Mature, Gore,
        # Seinen or simply "зрелое", so requiring every attached snapshot to
        # say false leaves ordinary works hidden (Vinland Saga had three such
        # false positives). Reclassify only rows carrying that recognisable
        # legacy shape and a public mature genre. Explicit-source mappings,
        # restrictive genres and snapshots written by the new four-level
        # classifier remain in control.
        await conn.execute(text(BACKFILL_LEGACY_CONTENT_RATINGS))
        # Genre links are shared metadata, so they are the most reliable
        # fallback for rows whose source snapshot predates content_rating.
        # Erotica/smut leave the public catalogue; ecchi, generic mature and
        # sexual-violence labels remain visible under the mature tier.
        await conn.execute(text("""
            UPDATE titles AS title
            SET content_rating = 'suggestive', is_adult = true
            WHERE title.content_rating IN ('safe', 'mature')
              AND EXISTS (
                  SELECT 1
                  FROM title_genres AS link
                  JOIN genres AS genre ON genre.id = link.genre_id
                  WHERE link.title_id = title.id
                    AND (
                        lower(genre.name) IN ('эротика', 'откровенное', 'инцест')
                        OR lower(COALESCE(genre.name_ru, '')) IN ('эротика', 'откровенное', 'инцест')
                        OR lower(COALESCE(genre.name_en, '')) IN ('erotica', 'smut', 'incest')
                    )
              )
        """))
        await conn.execute(text("""
            UPDATE titles AS title
            SET content_rating = 'mature', is_adult = false
            WHERE title.content_rating = 'safe'
              AND EXISTS (
                  SELECT 1
                  FROM title_genres AS link
                  JOIN genres AS genre ON genre.id = link.genre_id
                  WHERE link.title_id = title.id
                    AND (
                        lower(genre.name) IN ('для взрослых', 'этти', 'сексуальное насилие')
                        OR lower(COALESCE(genre.name_ru, '')) IN ('для взрослых', 'этти', 'сексуальное насилие')
                        OR lower(COALESCE(genre.name_en, '')) IN ('mature', 'ecchi', 'sexual violence')
                    )
              )
        """))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_titles_content_rating "
            "ON titles (content_rating)"
        ))
        # An imported title's cover is served by this API, not by the source
        # that was scraped: the source refuses a request that does not come
        # from its own pages. Rows still pointing at the source get the proxy
        # path instead.
        await conn.execute(text("""
            UPDATE titles AS title
            SET cover_image = '/api/mwx/covers/' || title.id
            FROM source_title_mappings AS mapping
            WHERE mapping.title_id = title.id
              AND mapping.source_key LIKE 'mwx-%'
              AND title.mangadex_id LIKE 'local:%'
              AND title.cover_image = mapping.metadata_snapshot ->> 'cover_image'
        """))
        # Those proxy paths were first written with an origin in front, so a
        # database filled in on a developer's machine hands out
        # http://localhost:8000/... to every visitor. Same fix as the team
        # images below: keep the path, drop the origin, apply it at read time
        # (app/services/cover_urls.py).
        await conn.execute(text("""
            UPDATE titles SET cover_image =
                substring(cover_image from position('/api/mwx/covers/' in cover_image))
            WHERE cover_image LIKE '%/api/mwx/covers/%'
              AND cover_image NOT LIKE '/api/mwx/covers/%'
        """))
        await conn.execute(text(
            "ALTER TABLE user_library ADD COLUMN IF NOT EXISTS "
            "reading_language VARCHAR NOT NULL DEFAULT 'ru'"
        ))
        await conn.execute(text(
            "ALTER TABLE user_library ADD COLUMN IF NOT EXISTS awareness_frontier VARCHAR"
        ))
        # Password recovery needs one mutable timestamp on an existing table;
        # create_all only creates the token table, it cannot add this column to
        # a Docker volume that already has users.
        await conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ"
        ))
        await conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 0"
        ))
        # Public reader profiles are opt-in. Each statistical section can be
        # withdrawn independently without making the identity page disappear.
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_is_public BOOLEAN NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_show_activity BOOLEAN NOT NULL DEFAULT true"))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_show_library BOOLEAN NOT NULL DEFAULT true"))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_show_ratings BOOLEAN NOT NULL DEFAULT true"))
        # Recommendation onboarding is opt-in for existing installations: only
        # accounts created by the new registration route set pending=true.
        await conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
            "recommendation_onboarding_pending BOOLEAN NOT NULL DEFAULT false"
        ))
        await conn.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
            "recommendation_profile_version INTEGER NOT NULL DEFAULT 1"
        ))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS user_recommendation_preferences (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                genre_id INTEGER NOT NULL REFERENCES genres(id) ON DELETE CASCADE,
                weight INTEGER NOT NULL DEFAULT 1 CHECK (weight BETWEEN 1 AND 3),
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_user_recommendation_preference UNIQUE (user_id, genre_id)
            )
        """))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_user_recommendation_preferences_user_id "
            "ON user_recommendation_preferences (user_id)"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_user_recommendation_preferences_genre_id "
            "ON user_recommendation_preferences (genre_id)"
        ))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS user_recommendation_feedback (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_user_recommendation_feedback UNIQUE (user_id, title_id)
            )
        """))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_user_recommendation_feedback_user_id "
            "ON user_recommendation_feedback (user_id)"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_user_recommendation_feedback_title_id "
            "ON user_recommendation_feedback (title_id)"
        ))
        # Preserve the complete, most recently touched legacy row before
        # enforcing the one-title-per-reader invariant.
        await conn.execute(text("""
            DELETE FROM user_library AS duplicate
            USING user_library AS survivor
            WHERE duplicate.user_id = survivor.user_id
              AND duplicate.title_id = survivor.title_id
              AND (COALESCE(duplicate.updated_at, duplicate.created_at, '-infinity'::timestamptz), duplicate.id)
                < (COALESCE(survivor.updated_at, survivor.created_at, '-infinity'::timestamptz), survivor.id)
        """))
        await conn.execute(text("DROP INDEX IF EXISTS ix_user_library_user_title"))
        await conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_user_library_user_title "
            "ON user_library (user_id, title_id)"
        ))
        # Imported collections keep a stable external identity, making every
        # later import an update of the same shelf rather than a duplicate.
        await conn.execute(text("ALTER TABLE collections ADD COLUMN IF NOT EXISTS source_key VARCHAR(32)"))
        await conn.execute(text("ALTER TABLE collections ADD COLUMN IF NOT EXISTS source_collection_id VARCHAR(160)"))
        await conn.execute(text("ALTER TABLE collections ADD COLUMN IF NOT EXISTS source_url VARCHAR"))
        await conn.execute(text("ALTER TABLE collections ADD COLUMN IF NOT EXISTS synced_at TIMESTAMPTZ"))
        await conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_collection_external_source "
            "ON collections (source_key, source_collection_id) "
            "WHERE source_key IS NOT NULL AND source_collection_id IS NOT NULL"
        ))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS profile_show_genres BOOLEAN NOT NULL DEFAULT true"))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id SERIAL PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash VARCHAR(64) NOT NULL UNIQUE,
                expires_at TIMESTAMPTZ NOT NULL,
                used_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_password_reset_tokens_user_id "
            "ON password_reset_tokens (user_id)"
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
        # A chapter comment now hangs off the logical chapter rather than off a
        # `chapters` row. Only a fraction of the catalogue has one: every other
        # chapter reaches the reader as a `source_releases` row, addressed by
        # minus its release id, which no foreign key to `chapters` can accept --
        # so posting on those failed outright. The logical chapter is also the
        # identity read progress already uses, and the one readers mean: one
        # chapter is one discussion however many teams have translated it.
        await conn.execute(text(
            "ALTER TABLE comments ADD COLUMN IF NOT EXISTS "
            "logical_chapter_id INTEGER REFERENCES logical_chapters(id) ON DELETE CASCADE"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_comments_logical_chapter_id ON comments (logical_chapter_id)"
        ))
        # Dropping the old column takes the old check constraint with it.
        await conn.execute(text("""
            DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM information_schema.columns
                           WHERE table_name = 'comments' AND column_name = 'chapter_id') THEN
                    UPDATE comments AS target SET logical_chapter_id = chapter.logical_chapter_id
                    FROM chapters AS chapter
                    WHERE chapter.id = target.chapter_id AND target.logical_chapter_id IS NULL;
                    ALTER TABLE comments DROP COLUMN chapter_id;
                END IF;
            END $$
        """))
        # Left by a chapter whose logical identity was deleted out from under it
        # (chapters.logical_chapter_id is ON DELETE SET NULL). No query can reach
        # such a row -- both targets are null -- and the cascade would have taken
        # it had the comment been attached to the logical chapter already.
        await conn.execute(text(
            "DELETE FROM comments WHERE title_id IS NULL AND logical_chapter_id IS NULL"
        ))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS dislikes_count INTEGER NOT NULL DEFAULT 0"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS is_spoiler BOOLEAN NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE comments ADD COLUMN IF NOT EXISTS edited_at TIMESTAMPTZ"))
        # Older startup code treated synthetic local IDs as MangaDex IDs,
        # producing a broken source option and guaranteed upstream 404s.
        await conn.execute(text("""
            DELETE FROM source_title_mappings
            WHERE source_key = 'mangadex' AND source_title_id LIKE 'local:%'
        """))
        await conn.execute(text("""
            INSERT INTO source_title_mappings (title_id, source_key, source_title_id, confirmed)
            SELECT id, 'mangadex', mangadex_id, true
            FROM titles
            WHERE mangadex_id NOT LIKE 'local:%'
            ON CONFLICT (source_key, source_title_id) DO NOTHING
        """))
        # Volume left the logical-chapter identity (see migration b58d0e2c4f13).
        # Fold the rows the old key had split apart, then narrow the constraint;
        # both steps are no-ops on a database that already has the new shape.
        await conn.execute(text("DROP TABLE IF EXISTS _logical_chapter_merge"))
        await conn.execute(text("""
            CREATE TEMPORARY TABLE _logical_chapter_merge AS
            SELECT id AS loser_id, keeper_id
            FROM (
                SELECT
                    id,
                    first_value(id) OVER (
                        PARTITION BY title_id, chapter_number
                        ORDER BY (volume_number <> '') DESC, id
                    ) AS keeper_id
                FROM logical_chapters
            ) AS ranked
            WHERE id <> keeper_id
        """))
        await conn.execute(text("""
            UPDATE logical_chapters AS keeper
            SET volume_number = donor.volume_number
            FROM (
                SELECT merge.keeper_id, min(loser.volume_number) AS volume_number
                FROM _logical_chapter_merge AS merge
                JOIN logical_chapters AS loser ON loser.id = merge.loser_id
                WHERE loser.volume_number <> ''
                GROUP BY merge.keeper_id
            ) AS donor
            WHERE keeper.id = donor.keeper_id AND keeper.volume_number = ''
        """))
        await conn.execute(text("""
            UPDATE source_releases AS release
            SET logical_chapter_id = merge.keeper_id
            FROM _logical_chapter_merge AS merge
            WHERE release.logical_chapter_id = merge.loser_id
        """))
        await conn.execute(text("""
            UPDATE chapters AS chapter
            SET logical_chapter_id = merge.keeper_id
            FROM _logical_chapter_merge AS merge
            WHERE chapter.logical_chapter_id = merge.loser_id
        """))
        # Wallet operations are immutable, but reward claims follow the
        # canonical logical chapter so a compatibility merge cannot make the
        # same completion earnable again. When both sides have a claim, keep
        # the keeper row and retain both historical ledger operations.
        await conn.execute(text("""
            DELETE FROM reading_reward_claims AS loser_claim
            USING _logical_chapter_merge AS merge
            WHERE loser_claim.logical_chapter_id = merge.loser_id
              AND EXISTS (
                  SELECT 1 FROM reading_reward_claims AS keeper_claim
                  WHERE keeper_claim.logical_chapter_id = merge.keeper_id
                    AND keeper_claim.user_id = loser_claim.user_id
              )
        """))
        await conn.execute(text("""
            UPDATE reading_reward_claims AS claim
            SET logical_chapter_id = merge.keeper_id
            FROM _logical_chapter_merge AS merge
            WHERE claim.logical_chapter_id = merge.loser_id
        """))
        await conn.execute(text("""
            DELETE FROM logical_chapters
            WHERE id IN (SELECT loser_id FROM _logical_chapter_merge)
        """))
        await conn.execute(text("DROP TABLE _logical_chapter_merge"))
        await conn.execute(text("""
            DO $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'uq_logical_chapter_number'
                      AND conrelid = 'logical_chapters'::regclass
                      AND pg_get_constraintdef(oid) LIKE '%volume_number%'
                ) THEN
                    ALTER TABLE logical_chapters DROP CONSTRAINT uq_logical_chapter_number;
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'uq_logical_chapter_number'
                      AND conrelid = 'logical_chapters'::regclass
                ) THEN
                    ALTER TABLE logical_chapters
                        ADD CONSTRAINT uq_logical_chapter_number
                        UNIQUE (title_id, chapter_number);
                END IF;
            END $$;
        """))
        await conn.execute(text("""
            INSERT INTO logical_chapters (title_id, volume_number, chapter_number)
            SELECT DISTINCT ON (title_id, chapter_number)
                   title_id, COALESCE(volume_number, ''), chapter_number
            FROM chapters
            -- Volume is an attribute, so any one non-empty value will do; DESC
            -- puts it ahead of the empty string.
            ORDER BY title_id, chapter_number, COALESCE(volume_number, '') DESC
            ON CONFLICT (title_id, chapter_number) DO NOTHING
        """))
        await conn.execute(text("""
            UPDATE chapters AS chapter
            SET logical_chapter_id = logical.id
            FROM logical_chapters AS logical
            WHERE chapter.logical_chapter_id IS NULL
              AND logical.title_id = chapter.title_id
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
        # Dropped rather than guarded against duplication: a database carrying the
        # old constraint has to lose it, and the definition below is the only one
        # that holds either way.
        await conn.execute(text("ALTER TABLE comments DROP CONSTRAINT IF EXISTS ck_comment_exactly_one_target"))
        await conn.execute(text("""
            ALTER TABLE comments ADD CONSTRAINT ck_comment_exactly_one_target
            CHECK ((title_id IS NOT NULL AND logical_chapter_id IS NULL)
                OR (title_id IS NULL AND logical_chapter_id IS NOT NULL))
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
        # Translation teams hosting their own chapters here. Spelled out rather
        # than left to create_all so an existing Docker volume upgrades in place.
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS teams (
                id SERIAL PRIMARY KEY,
                slug VARCHAR NOT NULL UNIQUE,
                name VARCHAR NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                avatar_url VARCHAR,
                banner_url VARCHAR,
                is_verified BOOLEAN NOT NULL DEFAULT false,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """))
        await conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_teams_slug ON teams (slug)"))
        # Avatars and banners were first written with the origin in front of the
        # path, which turned changing the domain into a database rewrite. The
        # origin is applied at read time now, so drop it from the rows that have
        # one -- the path that follows it is already the right value.
        for image_column in ("avatar_url", "banner_url"):
            await conn.execute(text(
                f"UPDATE teams SET {image_column} = "
                f"substring({image_column} from position('/api/uploads/teams/' in {image_column})) "
                f"WHERE {image_column} LIKE '%/api/uploads/teams/%' "
                f"AND {image_column} NOT LIKE '/api/uploads/teams/%'"
            ))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS team_links (
                id SERIAL PRIMARY KEY,
                team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                kind VARCHAR NOT NULL,
                url VARCHAR NOT NULL,
                label VARCHAR,
                position INTEGER NOT NULL DEFAULT 0
            )
        """))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_links_team_id ON team_links (team_id)"))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS team_members (
                id SERIAL PRIMARY KEY,
                team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role VARCHAR NOT NULL DEFAULT 'editor',
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_team_member UNIQUE (team_id, user_id)
            )
        """))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_members_team_id ON team_members (team_id)"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_members_user_id ON team_members (user_id)"))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS chapter_pages (
                id SERIAL PRIMARY KEY,
                release_id INTEGER NOT NULL REFERENCES source_releases(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                storage_key VARCHAR NOT NULL,
                content_hash VARCHAR(64) NOT NULL,
                content_type VARCHAR NOT NULL,
                byte_size INTEGER NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                CONSTRAINT uq_chapter_page_position UNIQUE (release_id, position)
            )
        """))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chapter_pages_release_id ON chapter_pages (release_id)"))
        # What the canaries saw last time. One row per signal, no id of its own:
        # the question is what is true now, not what was ever true, and keeping
        # a history here would only invite a query nobody wrote.
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS canary_snapshots (
                signal VARCHAR PRIMARY KEY,
                observed JSON NOT NULL,
                streak INTEGER NOT NULL DEFAULT 0,
                observed_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
        """))
        await conn.execute(text(
            "ALTER TABLE source_releases ADD COLUMN IF NOT EXISTS "
            "team_id INTEGER REFERENCES teams(id) ON DELETE SET NULL"
        ))
        await conn.execute(text(
            "ALTER TABLE source_releases ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_source_releases_team_id ON source_releases (team_id)"
        ))
        # The two halves of the orphaned-release canary's question: which
        # retired chapters are there, and does an available release of the same
        # chapter in the same language still exist. Without them the query is a
        # parallel sequential scan of the whole 320 MB table plus a hash of its
        # available side -- 453 ms and 115000 buffers every pass, which is a
        # canary that evicts the readers' data to ask whether the readers are
        # being served. With them it is 37 ms and reads nothing from disk.
        #
        # Both are partial, which is what makes them small enough for that to
        # be true: 1.4 MB and 15 MB against a table where a full index on one
        # column is 19 MB. They fit in shared_buffers, so the first pass after
        # a container start is warm on the only pages it needs.
        #
        # The predicate spellings are load-bearing and must stay as they are.
        # PostgreSQL only uses a partial index when it can prove the query's
        # WHERE implies the index's, and SQLAlchemy renders `~Column` as
        # `NOT source_releases.is_available`. Writing either predicate as
        # `is_available = false` here would leave both indexes built, ignored
        # and undetectable except by reading a plan.
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_source_releases_retired "
            "ON source_releases (source_key, logical_chapter_id, language, updated_at) "
            "WHERE NOT is_available"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_source_releases_available_logical "
            "ON source_releases (logical_chapter_id, language) WHERE is_available"
        ))
        # Searching by name used to expand every title's JSON names row by row,
        # over the whole catalogue, twice per request and once per word typed.
        # `search_text` is those names flattened into one lowercase string that
        # a trigram index can answer from. A trigger fills it rather than the
        # code paths that write titles, because there are four of them now and
        # a trigger cannot be forgotten by the fifth.
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.execute(text("ALTER TABLE titles ADD COLUMN IF NOT EXISTS search_text TEXT"))
        await conn.execute(text("""
            CREATE OR REPLACE FUNCTION titles_search_text(
                main_title TEXT, alt JSON, localized JSON
            ) RETURNS TEXT LANGUAGE sql STABLE AS $function$
                SELECT lower(
                    coalesce(main_title, '')
                    || ' ' || coalesce(
                        CASE WHEN json_typeof(alt) = 'array' THEN (
                            SELECT string_agg(value, ' ')
                            FROM json_array_elements_text(alt)
                        ) END, '')
                    || ' ' || coalesce(
                        CASE WHEN json_typeof(localized) = 'object' THEN (
                            SELECT string_agg(value, ' ')
                            FROM json_each_text(localized)
                        ) END, '')
                )
            $function$
        """))
        await conn.execute(text("""
            CREATE OR REPLACE FUNCTION titles_fill_search_text() RETURNS trigger
            LANGUAGE plpgsql AS $function$
            BEGIN
                NEW.search_text := titles_search_text(
                    NEW.title, NEW.alt_titles, NEW.localized_titles
                );
                RETURN NEW;
            END;
            $function$
        """))
        await conn.execute(text("DROP TRIGGER IF EXISTS trg_titles_search_text ON titles"))
        await conn.execute(text("""
            CREATE TRIGGER trg_titles_search_text
            BEFORE INSERT OR UPDATE OF title, alt_titles, localized_titles ON titles
            FOR EACH ROW EXECUTE FUNCTION titles_fill_search_text()
        """))
        await conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_titles_search_text_trgm
            ON titles USING gin (search_text gin_trgm_ops)
        """))
        # Rows that predate the column, and any the trigger has not seen since
        # the expression above last changed. Comparing rather than filling only
        # the empty ones costs a few seconds of startup and means a change to
        # the expression reaches the whole catalogue by itself.
        await conn.execute(text("""
            UPDATE titles SET search_text = titles_search_text(
                title, alt_titles, localized_titles
            )
            WHERE search_text IS DISTINCT FROM titles_search_text(
                title, alt_titles, localized_titles
            )
        """))
        # `title_name_keys` is the same idea one step further: the normalised
        # names that matching a source card looks a title up by, stored instead
        # of assembled from the whole catalogue on every pass.
        #
        # This trigger deliberately computes nothing. `search_text` can be
        # written in SQL because `lower()` is `lower()` anywhere; a normalised
        # match key cannot, because `normalized_name` folds with `casefold` and
        # strips by Python's notion of a word character, and plpgsql's nearest
        # equivalents disagree about the sharp s, the final sigma and whatever
        # the database ctype currently calls a letter. A second spelling would
        # also be the one piece of matching logic this repository cannot test:
        # the test database is SQLite. So SQL records only that a row's names
        # changed, which cannot be got wrong, and Python writes the keys.
        await conn.execute(text("""
            CREATE OR REPLACE FUNCTION titles_queue_name_keys() RETURNS trigger
            LANGUAGE plpgsql AS $function$
            BEGIN
                INSERT INTO title_name_key_queue (title_id) VALUES (NEW.id)
                ON CONFLICT DO NOTHING;
                RETURN NULL;
            END;
            $function$
        """))
        await conn.execute(text("DROP TRIGGER IF EXISTS trg_titles_name_keys ON titles"))
        # The column list must stay in step with `title_match.names_from`,
        # which reads exactly these three. A fourth name column added there and
        # not here would simply never be matched on.
        await conn.execute(text("""
            CREATE TRIGGER trg_titles_name_keys
            AFTER INSERT OR UPDATE OF title, alt_titles, localized_titles ON titles
            FOR EACH ROW EXECUTE FUNCTION titles_queue_name_keys()
        """))
        # Which version of `normalized_name` wrote the stored keys. When it
        # changes they are all suspect and only a rebuild is right, so the
        # table is emptied and the next pass fills it again -- what the
        # `IS DISTINCT FROM` refill above does for `search_text`, which can
        # compare the expression from SQL where this cannot. Kept as the
        # table's comment rather than as a table holding a single row.
        assert NAME_KEY_VERSION.isalnum()  # it is inlined below, not bound
        stored = await conn.scalar(text(
            "SELECT obj_description('title_name_keys'::regclass, 'pg_class')"
        ))
        if stored != NAME_KEY_VERSION:
            await conn.execute(text("TRUNCATE title_name_keys"))
            await conn.execute(text("DELETE FROM title_name_key_queue"))
            await conn.execute(text(
                f"COMMENT ON TABLE title_name_keys IS '{NAME_KEY_VERSION}'"
            ))
        # The ambiguity queue keeps what it judged from, so an administrator can
        # compare two candidates without the page asking the source again.
        await conn.execute(text(
            "ALTER TABLE mwx_catalog_candidates ADD COLUMN IF NOT EXISTS match_ids JSON"
        ))
        await conn.execute(text(
            "ALTER TABLE mwx_catalog_cursors ADD COLUMN IF NOT EXISTS "
            "empty_attempts INTEGER NOT NULL DEFAULT 0"
        ))
        await conn.execute(text(
            "ALTER TABLE mwx_catalog_cursors ADD COLUMN IF NOT EXISTS "
            "exhausted BOOLEAN NOT NULL DEFAULT FALSE"
        ))
        await conn.execute(text(
            "ALTER TABLE mwx_catalog_candidates ADD COLUMN IF NOT EXISTS metadata_snapshot JSON"
        ))
        await conn.execute(text(
            "ALTER TABLE mwx_catalog_candidates ADD COLUMN IF NOT EXISTS match_scores JSON"
        ))
        # The queue is paged over these, one row per work rather than per site.
        await conn.execute(text(
            "ALTER TABLE mwx_catalog_candidates ADD COLUMN IF NOT EXISTS group_key VARCHAR"
        ))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_mwx_catalog_candidates_group_key "
            "ON mwx_catalog_candidates (group_key)"
        ))
        # The catalogue pass now looks an author up by name for every imported
        # title, which is a sequential scan of the table without this.
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_authors_name ON authors (name)"))
        # The two halves of one table: a short authored list of genres and a
        # long list of imported tags. Both filters read the same rows before
        # this, so both offered all 194 options.
        await conn.execute(text(
            "ALTER TABLE genres ADD COLUMN IF NOT EXISTS kind VARCHAR NOT NULL DEFAULT 'tag'"
        ))
        # The catalogue is read in two languages; one `name` column can only
        # be in one of them, and which one depended on who imported the row.
        await conn.execute(text("ALTER TABLE genres ADD COLUMN IF NOT EXISTS name_ru VARCHAR"))
        await conn.execute(text("ALTER TABLE genres ADD COLUMN IF NOT EXISTS name_en VARCHAR"))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_genres_kind ON genres (kind)"
        ))
        # The join table is keyed (title_id, genre_id), so every catalogue
        # filter -- which asks the opposite question, which titles wear this
        # genre -- scanned all four hundred and seventy thousand rows.
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_title_genres_genre_id ON title_genres (genre_id, title_id)"
        ))
    logger.info("Таблицы созданы")


async def seed_genres():
    """Приводит словарь жанров и тегов к каноническому виду.

    The vocabulary is closed: importers resolve a label through the alias
    table and skip what they cannot place, so this is the only writer of
    the genres table. Rows an older build created and this list no longer
    names are left alone -- clearing them out is the merge script's job,
    because that moves title links and cannot be part of every startup.
    """
    async with async_session() as db:
        existing = list((await db.execute(select(Genre))).scalars())
        rows = {genre.slug: genre for genre in existing}
        by_name = {alias_key(genre.name): genre for genre in existing}
        for slug, (kind, name_ru, name_en) in CANON.items():
            genre = rows.get(slug)
            if genre is None:
                # No row wears this slug, but one may wear the name under an
                # older slug -- "Boys' Love" was slugged with the apostrophe
                # still in it, which then travelled into catalogue URLs.
                genre = by_name.get(alias_key(name_ru)) or by_name.get(alias_key(name_en))
                if genre is not None:
                    genre.slug = slug
                else:
                    genre = Genre(name=name_ru, slug=slug)
                    db.add(genre)
            genre.kind, genre.name_ru, genre.name_en = kind, name_ru, name_en
        await db.flush()

        ids = {
            genre.slug: genre.id
            for genre in (await db.execute(select(Genre))).scalars()
        }
        known = {
            row.alias: row.genre_id
            for row in (await db.execute(select(GenreAlias))).scalars()
        }
        added = 0
        # A slug and an English name are often the same word, so the stream
        # repeats itself; the alias is the key, so collapse it before writing.
        for alias, slug in dict(iter_aliases()).items():
            genre_id = ids.get(slug)
            if genre_id is None or known.get(alias) == genre_id:
                continue
            if alias in known:
                # The spelling moved to another genre: the map is the authority.
                await db.execute(
                    update(GenreAlias).where(GenreAlias.alias == alias).values(genre_id=genre_id)
                )
            else:
                db.add(GenreAlias(alias=alias, genre_id=genre_id))
            added += 1
        await db.commit()
    logger.info("Словарь: %d жанров и тегов, %d написаний обновлено", len(CANON), added)


async def seed_frame_catalog():
    """Add built-in products once; subsequent catalogue edits belong to PostgreSQL."""
    async with async_session() as db:
        added = await seed_avatar_frames(db)
        await db.commit()
    logger.info("Каталог рамок: добавлено %d", added)


async def ensure_avatar_frame_constraints():
    """Add the legacy ownership FK only after its catalogue rows have been seeded."""
    async with engine.begin() as conn:
        await conn.execute(text("""
            DO $$ BEGIN
                ALTER TABLE user_avatar_frames
                ADD CONSTRAINT fk_user_avatar_frames_catalog
                FOREIGN KEY (frame_slug) REFERENCES avatar_frames(slug) ON DELETE RESTRICT
                NOT VALID;
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
        """))
        await conn.execute(text(
            "ALTER TABLE user_avatar_frames VALIDATE CONSTRAINT fk_user_avatar_frames_catalog"
        ))


async def main():
    await create_tables()
    await seed_frame_catalog()
    await ensure_avatar_frame_constraints()
    await seed_genres()
    logger.info("Инициализация завершена!")


if __name__ == "__main__":
    asyncio.run(main())
