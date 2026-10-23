\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE parser_issue_link_fixes (
    title_id integer PRIMARY KEY,
    source_key text NOT NULL,
    old_url text NOT NULL,
    new_url text NOT NULL,
    UNIQUE (source_key, old_url),
    UNIQUE (source_key, new_url)
) ON COMMIT DROP;

INSERT INTO parser_issue_link_fixes (
    title_id, source_key, old_url, new_url
) VALUES
    (99121, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/female-lead-s-mother-and-male-lead-s-dad-are-married-abs3VIt',
     'https://mangapoisk.me/manga/female-lead-s-mother-and-male-lead-s-dad-are-married-abs3CxS'),
    (173301, 'mwx-remanga',
     'https://remanga.org/manga/neobyknovennyj-drakon',
     'https://remanga.org/manga/strange_dragon');

DO $$
DECLARE
    missing text;
    duplicates text;
BEGIN
    SELECT string_agg(fix.title_id::text, ', ' ORDER BY fix.title_id)
    INTO missing
    FROM parser_issue_link_fixes AS fix
    LEFT JOIN source_title_mappings AS mapping
      ON mapping.title_id = fix.title_id
     AND mapping.source_key = fix.source_key
     AND mapping.source_title_id IN (fix.old_url, fix.new_url)
    WHERE mapping.id IS NULL;

    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'Expected source mappings were not found for title ids: %', missing;
    END IF;

    SELECT string_agg(grouped.title_id::text, ', ' ORDER BY grouped.title_id)
    INTO duplicates
    FROM (
        SELECT fix.title_id
        FROM parser_issue_link_fixes AS fix
        JOIN source_title_mappings AS mapping
          ON mapping.title_id = fix.title_id
         AND mapping.source_key = fix.source_key
         AND mapping.source_title_id IN (fix.old_url, fix.new_url)
        GROUP BY fix.title_id
        HAVING count(*) <> 1
    ) AS grouped;

    IF duplicates IS NOT NULL THEN
        RAISE EXCEPTION 'Expected exactly one source mapping for title ids: %', duplicates;
    END IF;
END $$;

DELETE FROM mwx_catalog_candidates AS candidate
USING parser_issue_link_fixes AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.new_url
  AND EXISTS (
      SELECT 1
      FROM mwx_catalog_candidates AS old_candidate
      WHERE old_candidate.source_key = fix.source_key
        AND old_candidate.source_title_id = fix.old_url
  );

UPDATE source_releases AS release
SET source_chapter_id = fix.new_url
        || substring(release.source_chapter_id FROM length(fix.old_url) + 1),
    updated_at = now()
FROM logical_chapters AS chapter, parser_issue_link_fixes AS fix
WHERE release.logical_chapter_id = chapter.id
  AND chapter.title_id = fix.title_id
  AND release.source_key = fix.source_key
  AND release.source_chapter_id LIKE fix.old_url || '/%';

UPDATE source_title_mappings AS mapping
SET source_title_id = fix.new_url,
    chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM parser_issue_link_fixes AS fix
WHERE mapping.title_id = fix.title_id
  AND mapping.source_key = fix.source_key
  AND mapping.source_title_id IN (fix.old_url, fix.new_url);

UPDATE mwx_catalog_candidates AS candidate
SET source_title_id = fix.new_url,
    title_id = fix.title_id,
    state = 'imported',
    error = NULL,
    updated_at = now()
FROM parser_issue_link_fixes AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.old_url;

UPDATE titles AS title
SET rating_seed_source_url = fix.new_url
FROM parser_issue_link_fixes AS fix
WHERE title.id = fix.title_id
  AND title.rating_seed_source_url = fix.old_url;

SELECT mapping.title_id, mapping.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error
FROM source_title_mappings AS mapping
JOIN parser_issue_link_fixes AS fix
  ON fix.title_id = mapping.title_id
 AND fix.source_key = mapping.source_key
ORDER BY mapping.title_id, mapping.source_key;

COMMIT;
