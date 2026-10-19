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
    (64280, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/the-nebula-s-civilization-abs3H1a',
     'https://mangapoisk.me/manga/the-nebula-s-civilization-abs3HLb'),
    (29291, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/return-to-survive-abs3Tg0',
     'https://mangapoisk.me/manga/return-to-survive-abs3Tjy'),
    (91000, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/the-wonderful-life-of-the-cursed-duchess',
     'https://mangapoisk.me/manga/the-wonderful-life-of-the-cursed-duchess-abs3NDm'),
    (37527, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/player-who-can-t-level-up-abs3HUb',
     'https://mangapoisk.me/manga/player-who-can-t-level-up-abs3UOC'),
    (26893, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/the-descent-of-the-demonic-master-abs3Joj',
     'https://mangapoisk.me/manga/the-descent-of-the-demonic-master-abs3hnP'),
    (66493, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-got-the-weakest-class-dragon-tamer',
     'https://mangapoisk.me/manga/i-got-the-weakest-class-dragon-tamer-abs36XI'),
    (85676, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/dungeon-history-abs3EPE',
     'https://mangapoisk.me/manga/dungeon-history-abs3InN'),
    (68516, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/magic-academy-s-genius-blinker',
     'https://mangapoisk.me/manga/magic-academy-s-genius-blinker-abs3rAD'),
    (44694, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-can-summon-god',
     'https://mangapoisk.me/manga/i-can-summon-god-abs3mjq'),
    (86590, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-ve-been-stuck-on-the-same-day-for-a-thousand-years-abs3Hzn',
     'https://mangapoisk.me/manga/i-ve-been-stuck-on-the-same-day-for-a-thousand-years-abs31zx');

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

CREATE TEMP TABLE remanga_identity_fixes (
    title_id integer PRIMARY KEY,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    UNIQUE (source_key, source_title_id)
) ON COMMIT DROP;

INSERT INTO remanga_identity_fixes (title_id, source_key, source_title_id) VALUES
    (182109, 'mwx-remanga',
     'https://remanga.org/manga/magicalexplorer--eroge-no-yuujin-kyara-ni-tensei-shitakedo-game-chishiki-tsukatte-jiyuu-ni-ikiru---------------'),
    (182726, 'mwx-remanga',
     'https://remanga.org/manga/ore-to-karera-to-kanojo-no-hanashi');

DO $$
DECLARE
    title_count integer;
    mapping_count integer;
BEGIN
    SELECT count(*) INTO title_count
    FROM titles
    WHERE id IN (SELECT title_id FROM remanga_identity_fixes);

    IF title_count <> 2 THEN
        RAISE EXCEPTION 'Expected both ReManga owner titles, found %', title_count;
    END IF;

    SELECT count(*) INTO mapping_count
    FROM source_title_mappings AS mapping
    WHERE mapping.source_key = 'mwx-remanga'
      AND (
          mapping.title_id IN (SELECT title_id FROM remanga_identity_fixes)
          OR mapping.source_title_id IN (
              SELECT source_title_id FROM remanga_identity_fixes
          )
      );

    IF mapping_count NOT BETWEEN 1 AND 2 THEN
        RAISE EXCEPTION 'Expected one or two affected ReManga mappings, found %',
            mapping_count;
    END IF;
END $$;

UPDATE source_releases AS release
SET is_available = false,
    updated_at = now()
FROM logical_chapters AS chapter
WHERE release.logical_chapter_id = chapter.id
  AND release.source_key = 'mwx-remanga'
  AND release.is_available
  AND (
      (chapter.title_id = 182109 AND release.source_chapter_id LIKE
       'https://remanga.org/manga/ore-to-karera-to-kanojo-no-hanashi/%')
      OR
      (chapter.title_id = 182726 AND release.source_chapter_id LIKE
       'https://remanga.org/manga/magicalexplorer--eroge-no-yuujin-kyara-ni-tensei-shitakedo-game-chishiki-tsukatte-jiyuu-ni-ikiru---------------/%')
  );

DELETE FROM source_title_mappings AS mapping
WHERE mapping.source_key = 'mwx-remanga'
  AND (
      mapping.title_id IN (SELECT title_id FROM remanga_identity_fixes)
      OR mapping.source_title_id IN (
          SELECT source_title_id FROM remanga_identity_fixes
      )
  );

INSERT INTO source_title_mappings (
    title_id, source_key, source_title_id, confirmed,
    chapter_refresh_error, chapter_refresh_failed_at, chapters_refreshed_at
)
SELECT title_id, source_key, source_title_id, true, NULL, NULL, NULL
FROM remanga_identity_fixes;

UPDATE mwx_catalog_candidates AS candidate
SET title_id = fix.title_id,
    state = 'imported',
    error = NULL,
    updated_at = now()
FROM remanga_identity_fixes AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.source_title_id
  AND (candidate.title_id IS NULL OR candidate.title_id IN (
      SELECT title_id FROM remanga_identity_fixes
  ));

DO $$
DECLARE
    bad_candidates integer;
BEGIN
    SELECT count(*) INTO bad_candidates
    FROM mwx_catalog_candidates AS candidate
    JOIN remanga_identity_fixes AS fix
      ON fix.source_key = candidate.source_key
     AND fix.source_title_id = candidate.source_title_id
    WHERE candidate.title_id IS DISTINCT FROM fix.title_id;

    IF bad_candidates <> 0 THEN
        RAISE EXCEPTION 'ReManga candidates still have % incorrect owners',
            bad_candidates;
    END IF;
END $$;

UPDATE titles
SET rating_seed = NULL,
    rating_seed_count = 0,
    rating_seed_source = NULL,
    rating_seed_source_url = NULL,
    rating_seed_checked_at = NULL
WHERE id IN (SELECT title_id FROM remanga_identity_fixes)
  AND rating_seed_source_url IN (
      SELECT source_title_id FROM remanga_identity_fixes
  );

CREATE TEMP TABLE parser_issue_retries (
    title_id integer PRIMARY KEY,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    UNIQUE (source_key, source_title_id)
) ON COMMIT DROP;

INSERT INTO parser_issue_retries (title_id, source_key, source_title_id) VALUES
    (60574, 'mwx-unicomics',
     'https://unicomics.ru/comics/series/x-man-1995-marvel'),
    (61428, 'mwx-mangabuff',
     'https://mangabuff.ru/manga/lyubovnice-moego-muzha');

DO $$
DECLARE
    missing text;
BEGIN
    SELECT string_agg(retry.title_id::text, ', ' ORDER BY retry.title_id)
    INTO missing
    FROM parser_issue_retries AS retry
    LEFT JOIN source_title_mappings AS mapping
      ON mapping.title_id = retry.title_id
     AND mapping.source_key = retry.source_key
     AND mapping.source_title_id = retry.source_title_id
    WHERE mapping.id IS NULL;

    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'Expected retry mappings were not found for title ids: %',
            missing;
    END IF;
END $$;

UPDATE source_title_mappings AS mapping
SET chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM parser_issue_retries AS retry
WHERE mapping.title_id = retry.title_id
  AND mapping.source_key = retry.source_key
  AND mapping.source_title_id = retry.source_title_id;

SELECT mapping.title_id, mapping.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error
FROM source_title_mappings AS mapping
WHERE (mapping.title_id, mapping.source_key) IN (
    SELECT title_id, source_key FROM parser_issue_link_fixes
    UNION ALL
    SELECT title_id, source_key FROM remanga_identity_fixes
    UNION ALL
    SELECT title_id, source_key FROM parser_issue_retries
)
ORDER BY mapping.title_id, mapping.source_key;

COMMIT;
