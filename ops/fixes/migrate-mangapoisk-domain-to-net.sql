\set ON_ERROR_STOP on

-- MangaPoisk moved its application and static hosts from .me to .net.
-- The adapter accepts old identifiers during deployment, while this repair
-- makes the persisted identities canonical and lets the sweep retry them.
BEGIN;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM source_title_mappings AS old_row
        JOIN source_title_mappings AS new_row
          ON new_row.source_key = old_row.source_key
         AND new_row.source_title_id = replace(
             old_row.source_title_id,
             'https://mangapoisk.me/',
             'https://mangapoisk.net/'
         )
         AND new_row.id <> old_row.id
        WHERE old_row.source_key = 'mwx-mangapoisk'
          AND old_row.source_title_id LIKE 'https://mangapoisk.me/%'
    ) THEN
        RAISE EXCEPTION 'MangaPoisk title identity collision during .net migration';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM source_releases AS old_row
        JOIN source_releases AS new_row
          ON new_row.source_key = old_row.source_key
         AND new_row.source_chapter_id = replace(
             old_row.source_chapter_id,
             'https://mangapoisk.me/',
             'https://mangapoisk.net/'
         )
         AND new_row.id <> old_row.id
        WHERE old_row.source_key = 'mwx-mangapoisk'
          AND old_row.source_chapter_id LIKE 'https://mangapoisk.me/%'
    ) THEN
        RAISE EXCEPTION 'MangaPoisk release identity collision during .net migration';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM mwx_catalog_candidates AS old_row
        JOIN mwx_catalog_candidates AS new_row
          ON new_row.source_key = old_row.source_key
         AND new_row.source_title_id = replace(
             old_row.source_title_id,
             'https://mangapoisk.me/',
             'https://mangapoisk.net/'
         )
         AND new_row.id <> old_row.id
        WHERE old_row.source_key = 'mwx-mangapoisk'
          AND old_row.source_title_id LIKE 'https://mangapoisk.me/%'
    ) THEN
        RAISE EXCEPTION 'MangaPoisk candidate identity collision during .net migration';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM title_artworks AS old_row
        JOIN title_artworks AS new_row
          ON new_row.title_id = old_row.title_id
         AND new_row.source_key = old_row.source_key
         AND new_row.source_image_id = replace(
             old_row.source_image_id,
             'mangapoisk.me',
             'mangapoisk.net'
         )
         AND new_row.id <> old_row.id
        WHERE old_row.source_key = 'mwx-mangapoisk'
          AND old_row.source_image_id LIKE '%mangapoisk.me%'
    ) THEN
        RAISE EXCEPTION 'MangaPoisk artwork identity collision during .net migration';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM source_releases AS release
        JOIN chapters AS old_chapter
          ON old_chapter.id = release.legacy_chapter_id
        JOIN chapters AS new_chapter
          ON new_chapter.mangadex_id = replace(
             old_chapter.mangadex_id,
             'https://mangapoisk.me/',
             'https://mangapoisk.net/'
         )
         AND new_chapter.id <> old_chapter.id
        WHERE release.source_key = 'mwx-mangapoisk'
          AND old_chapter.mangadex_id LIKE 'https://mangapoisk.me/%'
    ) THEN
        RAISE EXCEPTION 'MangaPoisk legacy chapter identity collision during .net migration';
    END IF;
END $$;

CREATE TEMP TABLE mangapoisk_domain_migration_audit (
    entity text PRIMARY KEY,
    changed integer NOT NULL
) ON COMMIT DROP;

WITH changed AS (
    UPDATE source_title_mappings
    SET source_title_id = replace(
            source_title_id,
            'https://mangapoisk.me/',
            'https://mangapoisk.net/'
        ),
        metadata_snapshot = CASE
            WHEN metadata_snapshot IS NULL THEN NULL
            ELSE replace(
                metadata_snapshot::text,
                'mangapoisk.me',
                'mangapoisk.net'
            )::json
        END,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL,
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND (
          source_title_id LIKE 'https://mangapoisk.me/%'
          OR metadata_snapshot::text LIKE '%mangapoisk.me%'
          OR chapter_refresh_error IS NOT NULL
          OR chapter_refresh_failed_at IS NOT NULL
      )
    RETURNING 1
)
INSERT INTO mangapoisk_domain_migration_audit
SELECT 'source_title_mappings', count(*) FROM changed;

WITH changed AS (
    UPDATE source_releases
    SET source_chapter_id = replace(
            source_chapter_id,
            'https://mangapoisk.me/',
            'https://mangapoisk.net/'
        ),
        external_url = replace(
            external_url,
            'https://mangapoisk.me/',
            'https://mangapoisk.net/'
        ),
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND (
          source_chapter_id LIKE 'https://mangapoisk.me/%'
          OR external_url LIKE 'https://mangapoisk.me/%'
      )
    RETURNING 1
)
INSERT INTO mangapoisk_domain_migration_audit
SELECT 'source_releases', count(*) FROM changed;

WITH changed AS (
    UPDATE chapters AS chapter
    SET mangadex_id = replace(
            chapter.mangadex_id,
            'https://mangapoisk.me/',
            'https://mangapoisk.net/'
        ),
        external_url = replace(
            chapter.external_url,
            'https://mangapoisk.me/',
            'https://mangapoisk.net/'
        )
    FROM source_releases AS release
    WHERE release.legacy_chapter_id = chapter.id
      AND release.source_key = 'mwx-mangapoisk'
      AND (
          chapter.mangadex_id LIKE 'https://mangapoisk.me/%'
          OR chapter.external_url LIKE 'https://mangapoisk.me/%'
      )
    RETURNING 1
)
INSERT INTO mangapoisk_domain_migration_audit
SELECT 'legacy_chapters', count(*) FROM changed;

WITH changed AS (
    UPDATE mwx_catalog_candidates
    SET source_title_id = replace(
            source_title_id,
            'https://mangapoisk.me/',
            'https://mangapoisk.net/'
        ),
        cover_image = replace(cover_image, 'mangapoisk.me', 'mangapoisk.net'),
        metadata_snapshot = CASE
            WHEN metadata_snapshot IS NULL THEN NULL
            ELSE replace(
                metadata_snapshot::text,
                'mangapoisk.me',
                'mangapoisk.net'
            )::json
        END,
        error = NULL,
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND (
          source_title_id LIKE 'https://mangapoisk.me/%'
          OR cover_image LIKE '%mangapoisk.me%'
          OR metadata_snapshot::text LIKE '%mangapoisk.me%'
      )
    RETURNING 1
)
INSERT INTO mangapoisk_domain_migration_audit
SELECT 'mwx_catalog_candidates', count(*) FROM changed;

WITH changed AS (
    UPDATE title_artworks
    SET source_image_id = replace(source_image_id, 'mangapoisk.me', 'mangapoisk.net'),
        image_url = replace(image_url, 'mangapoisk.me', 'mangapoisk.net'),
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND (
          source_image_id LIKE '%mangapoisk.me%'
          OR image_url LIKE '%mangapoisk.me%'
      )
    RETURNING 1
)
INSERT INTO mangapoisk_domain_migration_audit
SELECT 'title_artworks', count(*) FROM changed;

WITH changed AS (
    UPDATE titles
    SET rating_seed_source_url = replace(
        rating_seed_source_url,
        'https://mangapoisk.me/',
        'https://mangapoisk.net/'
    )
    WHERE rating_seed_source_url LIKE 'https://mangapoisk.me/%'
    RETURNING 1
)
INSERT INTO mangapoisk_domain_migration_audit
SELECT 'rating_seeds', count(*) FROM changed;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM source_title_mappings
        WHERE source_key = 'mwx-mangapoisk'
          AND (
              source_title_id LIKE '%mangapoisk.me%'
              OR metadata_snapshot::text LIKE '%mangapoisk.me%'
          )
    ) OR EXISTS (
        SELECT 1 FROM source_releases
        WHERE source_key = 'mwx-mangapoisk'
          AND (
              source_chapter_id LIKE '%mangapoisk.me%'
              OR external_url LIKE '%mangapoisk.me%'
          )
    ) OR EXISTS (
        SELECT 1
        FROM source_releases AS release
        JOIN chapters AS chapter
          ON chapter.id = release.legacy_chapter_id
        WHERE release.source_key = 'mwx-mangapoisk'
          AND (
              chapter.mangadex_id LIKE '%mangapoisk.me%'
              OR chapter.external_url LIKE '%mangapoisk.me%'
          )
    ) OR EXISTS (
        SELECT 1 FROM mwx_catalog_candidates
        WHERE source_key = 'mwx-mangapoisk'
          AND (
              source_title_id LIKE '%mangapoisk.me%'
              OR cover_image LIKE '%mangapoisk.me%'
              OR metadata_snapshot::text LIKE '%mangapoisk.me%'
          )
    ) OR EXISTS (
        SELECT 1 FROM title_artworks
        WHERE source_key = 'mwx-mangapoisk'
          AND (source_image_id LIKE '%mangapoisk.me%' OR image_url LIKE '%mangapoisk.me%')
    ) OR EXISTS (
        SELECT 1 FROM titles
        WHERE rating_seed_source_url LIKE '%mangapoisk.me%'
    ) THEN
        RAISE EXCEPTION 'Legacy MangaPoisk .me URL remains after migration';
    END IF;
END $$;

SELECT entity, changed
FROM mangapoisk_domain_migration_audit
ORDER BY entity;

SELECT count(*) AS canonical_mappings,
       count(*) FILTER (WHERE chapter_refresh_error IS NOT NULL) AS failed_mappings
FROM source_title_mappings
WHERE source_key = 'mwx-mangapoisk'
  AND source_title_id LIKE 'https://mangapoisk.net/%';

COMMIT;
