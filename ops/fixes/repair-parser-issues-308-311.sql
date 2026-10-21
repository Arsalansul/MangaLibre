\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE mangapoisk_link_fixes (
    title_id integer PRIMARY KEY,
    old_url text NOT NULL UNIQUE,
    new_url text NOT NULL UNIQUE
) ON COMMIT DROP;

INSERT INTO mangapoisk_link_fixes (title_id, old_url, new_url) VALUES
    (87722,
     'https://mangapoisk.me/manga/reincarnation-of-the-god-of-war-abs3aWX',
     'https://mangapoisk.me/manga/reincarnation-of-the-god-of-war-abs3Jok'),
    (74073,
     'https://mangapoisk.me/manga/how-a-catastrophic-necromancer-retires',
     'https://mangapoisk.me/manga/how-a-catastrophic-necromancer-retires-abs3cL4'),
    (57541,
     'https://mangapoisk.me/manga/this-life-as-a-villain-abs3UXZ',
     'https://mangapoisk.me/manga/this-life-as-a-villain-abs3OOy'),
    (93830,
     'https://mangapoisk.me/manga/i-ve-been-stuck-on-this-day-for-thee-thousand-years-abs3USD',
     'https://mangapoisk.me/manga/i-ve-been-stuck-on-this-day-for-thee-thousand-years-abs3Llm');

DO $$
DECLARE
    missing text;
    duplicates text;
BEGIN
    SELECT string_agg(fix.title_id::text, ', ' ORDER BY fix.title_id)
    INTO missing
    FROM mangapoisk_link_fixes AS fix
    LEFT JOIN source_title_mappings AS mapping
      ON mapping.title_id = fix.title_id
     AND mapping.source_key = 'mwx-mangapoisk'
     AND mapping.source_title_id IN (fix.old_url, fix.new_url)
    WHERE mapping.id IS NULL;

    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'Expected MangaPoisk mappings were not found for title ids: %', missing;
    END IF;

    SELECT string_agg(grouped.title_id::text, ', ' ORDER BY grouped.title_id)
    INTO duplicates
    FROM (
        SELECT fix.title_id
        FROM mangapoisk_link_fixes AS fix
        JOIN source_title_mappings AS mapping
          ON mapping.title_id = fix.title_id
         AND mapping.source_key = 'mwx-mangapoisk'
         AND mapping.source_title_id IN (fix.old_url, fix.new_url)
        GROUP BY fix.title_id
        HAVING count(*) <> 1
    ) AS grouped;

    IF duplicates IS NOT NULL THEN
        RAISE EXCEPTION 'Expected exactly one MangaPoisk mapping for title ids: %', duplicates;
    END IF;
END $$;

DELETE FROM mwx_catalog_candidates AS candidate
USING mangapoisk_link_fixes AS fix
WHERE candidate.source_key = 'mwx-mangapoisk'
  AND candidate.source_title_id = fix.new_url
  AND EXISTS (
      SELECT 1
      FROM mwx_catalog_candidates AS old_candidate
      WHERE old_candidate.source_key = 'mwx-mangapoisk'
        AND old_candidate.source_title_id = fix.old_url
  );

UPDATE source_releases AS release
SET source_chapter_id = fix.new_url
        || substring(release.source_chapter_id FROM length(fix.old_url) + 1),
    updated_at = now()
FROM logical_chapters AS chapter, mangapoisk_link_fixes AS fix
WHERE release.logical_chapter_id = chapter.id
  AND chapter.title_id = fix.title_id
  AND release.source_key = 'mwx-mangapoisk'
  AND release.source_chapter_id LIKE fix.old_url || '/%';

UPDATE source_title_mappings AS mapping
SET source_title_id = fix.new_url,
    chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM mangapoisk_link_fixes AS fix
WHERE mapping.title_id = fix.title_id
  AND mapping.source_key = 'mwx-mangapoisk'
  AND mapping.source_title_id IN (fix.old_url, fix.new_url);

UPDATE mwx_catalog_candidates AS candidate
SET source_title_id = fix.new_url,
    title_id = fix.title_id,
    state = 'imported',
    error = NULL,
    updated_at = now()
FROM mangapoisk_link_fixes AS fix
WHERE candidate.source_key = 'mwx-mangapoisk'
  AND candidate.source_title_id = fix.old_url;

UPDATE titles AS title
SET rating_seed_source_url = fix.new_url
FROM mangapoisk_link_fixes AS fix
WHERE title.id = fix.title_id
  AND title.rating_seed_source_url = fix.old_url;

SELECT mapping.title_id, mapping.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error
FROM source_title_mappings AS mapping
JOIN mangapoisk_link_fixes AS fix ON fix.title_id = mapping.title_id
WHERE mapping.source_key = 'mwx-mangapoisk'
ORDER BY mapping.title_id;

COMMIT;
