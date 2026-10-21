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
    (35396, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-became-the-ugly-lady-abs3Hh4',
     'https://mangapoisk.me/manga/i-became-the-ugly-lady-abs3Y2L'),
    (76923, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/a-regressor-s-tale-of-cultivation',
     'https://mangapoisk.me/manga/a-regressor-s-tale-of-cultivation-abs3kMk');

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

CREATE TEMP TABLE parser_issue_retirements (
    title_id integer PRIMARY KEY,
    source_key text NOT NULL,
    dead_url text NOT NULL,
    reason text NOT NULL,
    UNIQUE (source_key, dead_url)
) ON COMMIT DROP;

INSERT INTO parser_issue_retirements (
    title_id, source_key, dead_url, reason
) VALUES
    (15030, 'mwx-remanga',
     'https://remanga.org/manga/minato_machi_neko_machi',
     'Source title permanently returns HTTP 404 and has no replacement in ReManga search');

DO $$
DECLARE
    retirement record;
    mapping_count integer;
    exact_mapping_count integer;
    available_releases integer;
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    FOR retirement IN SELECT * FROM parser_issue_retirements ORDER BY title_id
    LOOP
        SELECT count(*),
               count(*) FILTER (WHERE source_title_id = retirement.dead_url)
        INTO mapping_count, exact_mapping_count
        FROM source_title_mappings
        WHERE title_id = retirement.title_id
          AND source_key = retirement.source_key;

        SELECT count(*)
        INTO available_releases
        FROM source_releases AS release
        JOIN logical_chapters AS chapter
          ON chapter.id = release.logical_chapter_id
        WHERE chapter.title_id = retirement.title_id
          AND release.source_key = retirement.source_key
          AND release.is_available;

        IF mapping_count > 0 AND (mapping_count <> 1 OR exact_mapping_count <> 1) THEN
            RAISE EXCEPTION 'Unexpected % mappings for title %: total %, exact %',
                retirement.source_key, retirement.title_id,
                mapping_count, exact_mapping_count;
        END IF;

        IF mapping_count = 0 AND available_releases > 0 THEN
            RAISE EXCEPTION 'Title % has no % mapping but still has % available release(s)',
                retirement.title_id, retirement.source_key, available_releases;
        END IF;

        UPDATE source_releases AS release
        SET is_available = false,
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = retirement.title_id
          AND release.source_key = retirement.source_key
          AND release.is_available;
        GET DIAGNOSTICS hidden_releases = ROW_COUNT;

        DELETE FROM source_title_mappings
        WHERE title_id = retirement.title_id
          AND source_key = retirement.source_key
          AND source_title_id = retirement.dead_url;
        GET DIAGNOSTICS removed_mappings = ROW_COUNT;

        IF mapping_count = 1 AND removed_mappings <> 1 THEN
            RAISE EXCEPTION 'Expected one % mapping for title %, removed %',
                retirement.source_key, retirement.title_id, removed_mappings;
        END IF;

        UPDATE mwx_catalog_candidates
        SET state = 'failed',
            error = retirement.reason,
            updated_at = now()
        WHERE source_key = retirement.source_key
          AND source_title_id = retirement.dead_url;

        UPDATE titles
        SET rating_seed = NULL,
            rating_seed_count = 0,
            rating_seed_source = NULL,
            rating_seed_source_url = NULL,
            rating_seed_checked_at = NULL
        WHERE id = retirement.title_id
          AND rating_seed_source_url = retirement.dead_url;

        RAISE NOTICE 'Retired % title %: % mapping(s) removed, % release(s) hidden',
            retirement.source_key, retirement.title_id,
            removed_mappings, hidden_releases;
    END LOOP;
END $$;

SELECT mapping.title_id, mapping.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error
FROM source_title_mappings AS mapping
JOIN parser_issue_link_fixes AS fix
  ON fix.title_id = mapping.title_id
 AND fix.source_key = mapping.source_key
ORDER BY mapping.title_id, mapping.source_key;

SELECT retirement.title_id, retirement.source_key,
       count(mapping.id) AS mappings_remaining,
       count(release.id) FILTER (WHERE release.is_available) AS available_releases_remaining
FROM parser_issue_retirements AS retirement
LEFT JOIN source_title_mappings AS mapping
  ON mapping.title_id = retirement.title_id
 AND mapping.source_key = retirement.source_key
LEFT JOIN logical_chapters AS chapter
  ON chapter.title_id = retirement.title_id
LEFT JOIN source_releases AS release
  ON release.logical_chapter_id = chapter.id
 AND release.source_key = retirement.source_key
GROUP BY retirement.title_id, retirement.source_key
ORDER BY retirement.title_id;

COMMIT;
