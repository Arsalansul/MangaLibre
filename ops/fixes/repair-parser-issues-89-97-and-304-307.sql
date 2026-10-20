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
    (39388, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/dungeon-house-abs3Git',
     'https://mangapoisk.me/manga/dungeon-house-abs39qU'),
    (45181, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/sovereign-of-judgement-abs3f3N',
     'https://mangapoisk.me/manga/sovereign-of-judgement-abs3jpf'),
    (85678, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/necromancer-i-am-the-disaster',
     'https://mangapoisk.me/manga/necromancer-i-am-the-disaster-abs3Jx0');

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

-- Issue #307: ReManga moved the work and the catalogue importer created an
-- empty local duplicate for the new URL. Keep the established MangaDex title,
-- move the live mapping to it, and remove only the strictly empty duplicate.
CREATE TEMP TABLE remanga_duplicate_merge (
    keep_id integer PRIMARY KEY,
    drop_id integer UNIQUE NOT NULL,
    source_key text NOT NULL,
    old_url text NOT NULL,
    new_url text NOT NULL,
    UNIQUE (source_key, old_url),
    UNIQUE (source_key, new_url)
) ON COMMIT DROP;

INSERT INTO remanga_duplicate_merge (
    keep_id, drop_id, source_key, old_url, new_url
) VALUES (
    14025, 180901, 'mwx-remanga',
    'https://remanga.org/manga/hanayome_to_futsuma_no_kishi',
    'https://remanga.org/manga/hanayome-to-futsuma-no-kishi---'
);

DO $$
DECLARE
    merge_row remanga_duplicate_merge%ROWTYPE;
    unsafe_dependencies integer;
    old_mappings integer;
    new_mappings integer;
BEGIN
    SELECT * INTO STRICT merge_row FROM remanga_duplicate_merge;

    IF NOT EXISTS (
        SELECT 1 FROM titles
        WHERE id = merge_row.keep_id
          AND mangadex_id = 'ed630f92-54f2-4eaa-8911-e07e055a6160'
    ) THEN
        RAISE EXCEPTION 'Expected canonical title % was not found', merge_row.keep_id;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM titles
        WHERE id = merge_row.drop_id
          AND mangadex_id LIKE 'local:%'
    ) THEN
        RAISE EXCEPTION 'Expected local duplicate title % was not found', merge_row.drop_id;
    END IF;

    SELECT
        (SELECT count(*) FROM logical_chapters WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM chapters WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM comments WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_favorites WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_ratings WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_library WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM reviews WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM title_relations WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM collection_items WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_recommendation_feedback
         WHERE title_id = merge_row.drop_id)
    INTO unsafe_dependencies;

    IF unsafe_dependencies <> 0 THEN
        RAISE EXCEPTION 'Duplicate title % has % non-movable dependencies',
            merge_row.drop_id, unsafe_dependencies;
    END IF;

    SELECT count(*) INTO old_mappings
    FROM source_title_mappings
    WHERE title_id = merge_row.keep_id
      AND source_key = merge_row.source_key
      AND source_title_id = merge_row.old_url;

    SELECT count(*) INTO new_mappings
    FROM source_title_mappings
    WHERE title_id = merge_row.drop_id
      AND source_key = merge_row.source_key
      AND source_title_id = merge_row.new_url;

    IF old_mappings <> 1 OR new_mappings <> 1 THEN
        RAISE EXCEPTION 'Expected old/new ReManga mappings were not found (% / %)',
            old_mappings, new_mappings;
    END IF;
END $$;

UPDATE source_releases AS release
SET is_available = false,
    updated_at = now()
FROM logical_chapters AS chapter, remanga_duplicate_merge AS fix
WHERE release.logical_chapter_id = chapter.id
  AND chapter.title_id = fix.keep_id
  AND release.source_key = fix.source_key
  AND release.is_available;

DELETE FROM source_title_mappings AS mapping
USING remanga_duplicate_merge AS fix
WHERE mapping.title_id = fix.keep_id
  AND mapping.source_key = fix.source_key
  AND mapping.source_title_id = fix.old_url;

UPDATE source_title_mappings AS mapping
SET title_id = fix.keep_id,
    chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM remanga_duplicate_merge AS fix
WHERE mapping.title_id = fix.drop_id
  AND mapping.source_key = fix.source_key
  AND mapping.source_title_id = fix.new_url;

INSERT INTO title_genres (title_id, genre_id)
SELECT fix.keep_id, link.genre_id
FROM title_genres AS link
JOIN remanga_duplicate_merge AS fix ON fix.drop_id = link.title_id
ON CONFLICT DO NOTHING;

DELETE FROM title_genres AS link
USING remanga_duplicate_merge AS fix
WHERE link.title_id = fix.drop_id;

INSERT INTO title_authors (title_id, author_id)
SELECT fix.keep_id, link.author_id
FROM title_authors AS link
JOIN remanga_duplicate_merge AS fix ON fix.drop_id = link.title_id
ON CONFLICT DO NOTHING;

DELETE FROM title_authors AS link
USING remanga_duplicate_merge AS fix
WHERE link.title_id = fix.drop_id;

UPDATE mwx_catalog_candidates AS candidate
SET title_id = fix.keep_id,
    state = 'imported',
    error = NULL,
    updated_at = now()
FROM remanga_duplicate_merge AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.new_url
  AND candidate.title_id = fix.drop_id;

UPDATE mwx_catalog_candidates AS candidate
SET state = 'failed',
    error = 'Source title moved; replacement is attached to canonical title 14025',
    updated_at = now()
FROM remanga_duplicate_merge AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.old_url;

UPDATE titles AS title
SET rating_seed = NULL,
    rating_seed_count = 0,
    rating_seed_source = NULL,
    rating_seed_source_url = NULL,
    rating_seed_checked_at = NULL
FROM remanga_duplicate_merge AS fix
WHERE title.id = fix.keep_id
  AND title.rating_seed_source_url = fix.old_url;

DO $$
DECLARE
    removed integer;
BEGIN
    DELETE FROM titles
    WHERE id = (SELECT drop_id FROM remanga_duplicate_merge);
    GET DIAGNOSTICS removed = ROW_COUNT;

    IF removed <> 1 THEN
        RAISE EXCEPTION 'Expected one empty duplicate title to be removed, removed %',
            removed;
    END IF;
END $$;

-- Issue #305: the reported URL belongs to another title and is now dead.
-- Retire that identity and restore only the live, exact mapping for #174142.
CREATE TEMP TABLE remanga_identity_repair (
    target_title_id integer PRIMARY KEY,
    former_owner_id integer UNIQUE NOT NULL,
    source_key text NOT NULL,
    dead_url text NOT NULL,
    correct_url text NOT NULL,
    UNIQUE (source_key, dead_url),
    UNIQUE (source_key, correct_url)
) ON COMMIT DROP;

INSERT INTO remanga_identity_repair (
    target_title_id, former_owner_id, source_key, dead_url, correct_url
) VALUES (
    174142, 173524, 'mwx-remanga',
    'https://remanga.org/manga/the-only-reason-why-a-reincarnated-daughter-is-doted-on-by-his-majesty-the-king',
    'https://remanga.org/manga/the-moon-whispers-the-story'
);

DO $$
DECLARE
    title_count integer;
    mapping_count integer;
BEGIN
    SELECT count(*) INTO title_count
    FROM titles
    WHERE id IN (
        SELECT target_title_id FROM remanga_identity_repair
        UNION ALL
        SELECT former_owner_id FROM remanga_identity_repair
    );

    IF title_count <> 2 THEN
        RAISE EXCEPTION 'Expected both ReManga identity titles, found %', title_count;
    END IF;

    SELECT count(*) INTO mapping_count
    FROM source_title_mappings AS mapping
    JOIN remanga_identity_repair AS fix
      ON mapping.source_key = fix.source_key
     AND (
          mapping.title_id IN (fix.target_title_id, fix.former_owner_id)
          OR mapping.source_title_id IN (fix.dead_url, fix.correct_url)
     );

    IF mapping_count NOT BETWEEN 1 AND 2 THEN
        RAISE EXCEPTION 'Expected one or two affected ReManga mappings, found %',
            mapping_count;
    END IF;
END $$;

UPDATE source_releases AS release
SET is_available = false,
    updated_at = now()
FROM logical_chapters AS chapter, remanga_identity_repair AS fix
WHERE release.logical_chapter_id = chapter.id
  AND release.source_key = fix.source_key
  AND release.is_available
  AND (
      chapter.title_id = fix.former_owner_id
      OR (
          chapter.title_id = fix.target_title_id
          AND release.source_chapter_id LIKE fix.dead_url || '/%'
      )
  );

DELETE FROM source_title_mappings AS mapping
USING remanga_identity_repair AS fix
WHERE mapping.source_key = fix.source_key
  AND (
      mapping.title_id IN (fix.target_title_id, fix.former_owner_id)
      OR mapping.source_title_id IN (fix.dead_url, fix.correct_url)
  );

INSERT INTO source_title_mappings (
    title_id, source_key, source_title_id, confirmed,
    chapter_refresh_error, chapter_refresh_failed_at, chapters_refreshed_at
)
SELECT target_title_id, source_key, correct_url, true, NULL, NULL, NULL
FROM remanga_identity_repair;

UPDATE mwx_catalog_candidates AS candidate
SET title_id = fix.target_title_id,
    state = 'imported',
    error = NULL,
    updated_at = now()
FROM remanga_identity_repair AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.correct_url
  AND (candidate.title_id IS NULL OR candidate.title_id IN (
      fix.target_title_id, fix.former_owner_id
  ));

UPDATE mwx_catalog_candidates AS candidate
SET title_id = fix.former_owner_id,
    state = 'failed',
    error = 'Source title page permanently returns HTTP 404',
    updated_at = now()
FROM remanga_identity_repair AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.dead_url
  AND (candidate.title_id IS NULL OR candidate.title_id IN (
      fix.target_title_id, fix.former_owner_id
  ));

UPDATE titles AS title
SET rating_seed = NULL,
    rating_seed_count = 0,
    rating_seed_source = NULL,
    rating_seed_source_url = NULL,
    rating_seed_checked_at = NULL
FROM remanga_identity_repair AS fix
WHERE title.id IN (fix.target_title_id, fix.former_owner_id)
  AND title.rating_seed_source_url IN (fix.dead_url, fix.correct_url);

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
    (83395, 'mwx-remanga',
     'https://remanga.org/manga/a-nobleman-with-a-wicked-sexual-habit-makes-a-faithful-harem-with-his-efforts',
     'Source title requires authorization unavailable to the public ReManga adapter'),
    (133332, 'mwx-remanga',
     'https://remanga.org/manga/awesome-necromancer',
     'Source title page permanently returns HTTP 404');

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
    UNION ALL
    SELECT keep_id, source_key FROM remanga_duplicate_merge
    UNION ALL
    SELECT target_title_id, source_key FROM remanga_identity_repair
)
ORDER BY mapping.title_id, mapping.source_key;

COMMIT;
