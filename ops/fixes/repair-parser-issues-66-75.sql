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

INSERT INTO parser_issue_link_fixes (title_id, source_key, old_url, new_url) VALUES
    (16034, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/my-boyfriend-is-a-jinyiwei',
     'https://mangapoisk.me/manga/my-boyfriend-is-a-jinyiwei-abs3DCK'),
    (28750, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/give-me-a-flower-and-i-ll-give-you-all-of-me-abs34vG',
     'https://mangapoisk.me/manga/give-me-a-flower-and-i-ll-give-you-all-of-me-abs3H0V'),
    (50430, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/duchess-who-sees-ghosts-abs3tXV',
     'https://mangapoisk.me/manga/duchess-who-sees-ghosts-abs3Fs0'),
    (28720, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/dungeon-reset-abs30qO',
     'https://mangapoisk.me/manga/dungeon-reset-abs3Hva'),
    (88940, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/the-game-s-addict-reset-abs36Mq',
     'https://mangapoisk.me/manga/the-game-s-addict-reset-abs3fAj'),
    (90602, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-started-with-a-mythical-talent-and-killed-the-god-with-one-sword',
     'https://mangapoisk.me/manga/i-started-with-a-mythical-talent-and-killed-the-god-with-one-sword-abs3obD'),
    (38543, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-decided-not-to-pretend-i-don-t-see-it-anymore-abs3bxL',
     'https://mangapoisk.me/manga/i-decided-not-to-pretend-i-don-t-see-it-anymore-abs3Gq2'),
    (69300, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/master-of-ancient-divine-weapons',
     'https://mangapoisk.me/manga/master-of-ancient-divine-weapons-abs3H06'),
    (43801, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-got-a-fake-job-at-the-academy-abs3dEE',
     'https://mangapoisk.me/manga/i-got-a-fake-job-at-the-academy-abs3T2o');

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

INSERT INTO parser_issue_retirements (title_id, source_key, dead_url, reason) VALUES
    (92882, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/flan-napolitano',
     'Source title page has no chapters and cannot be synchronized');

DO $$
DECLARE
    retirement record;
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    FOR retirement IN SELECT * FROM parser_issue_retirements ORDER BY title_id
    LOOP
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

        IF removed_mappings <> 1 THEN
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
WHERE (mapping.title_id, mapping.source_key) IN (
    SELECT title_id, source_key FROM parser_issue_link_fixes
)
ORDER BY mapping.title_id;

COMMIT;
