\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE parser_issue_link_fix (
    issue_number integer PRIMARY KEY,
    title_id integer NOT NULL,
    source_key text NOT NULL,
    old_url text NOT NULL,
    new_url text NOT NULL,
    UNIQUE (title_id, source_key),
    UNIQUE (source_key, old_url),
    UNIQUE (source_key, new_url)
) ON COMMIT DROP;

INSERT INTO parser_issue_link_fix (
    issue_number, title_id, source_key, old_url, new_url
) VALUES (
    560,
    11718,
    'mwx-remanga',
    'https://remanga.org/manga/<29.04.2026>black_clover_',
    'https://remanga.org/manga/<13.10.2026>black_clover_'
);

DO $$
DECLARE
    fix parser_issue_link_fix%ROWTYPE;
    mapping_count integer;
    moved_releases integer;
    changed_mappings integer;
BEGIN
    SELECT * INTO STRICT fix FROM parser_issue_link_fix;

    SELECT count(*)
    INTO mapping_count
    FROM source_title_mappings
    WHERE title_id = fix.title_id
      AND source_key = fix.source_key
      AND source_title_id IN (fix.old_url, fix.new_url);

    IF mapping_count <> 1 THEN
        RAISE EXCEPTION
            'Issue %: expected one % mapping for title %, found %',
            fix.issue_number,
            fix.source_key,
            fix.title_id,
            mapping_count;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM source_title_mappings
        WHERE source_key = fix.source_key
          AND source_title_id = fix.new_url
          AND title_id <> fix.title_id
    ) THEN
        RAISE EXCEPTION
            'Issue %: new % identity is already mapped to another title',
            fix.issue_number,
            fix.source_key;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM mwx_catalog_candidates
        WHERE source_key = fix.source_key
          AND source_title_id IN (fix.old_url, fix.new_url)
          AND title_id IS NOT NULL
          AND title_id <> fix.title_id
    ) THEN
        RAISE EXCEPTION
            'Issue %: old or new catalogue candidate belongs to another title',
            fix.issue_number;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM source_releases AS old_release
        JOIN logical_chapters AS chapter
          ON chapter.id = old_release.logical_chapter_id
        JOIN source_releases AS new_release
          ON new_release.source_key = fix.source_key
         AND new_release.source_chapter_id = fix.new_url
             || substring(
                 old_release.source_chapter_id
                 FROM length(fix.old_url) + 1
             )
         AND new_release.id <> old_release.id
        WHERE chapter.title_id = fix.title_id
          AND old_release.source_key = fix.source_key
          AND left(old_release.source_chapter_id, length(fix.old_url)) = fix.old_url
    ) THEN
        RAISE EXCEPTION
            'Issue %: old and new % release identities overlap',
            fix.issue_number,
            fix.source_key;
    END IF;

    UPDATE source_releases AS release
    SET source_chapter_id = fix.new_url
            || substring(
                release.source_chapter_id
                FROM length(fix.old_url) + 1
            ),
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = fix.title_id
      AND release.source_key = fix.source_key
      AND left(release.source_chapter_id, length(fix.old_url)) = fix.old_url;
    GET DIAGNOSTICS moved_releases = ROW_COUNT;

    UPDATE source_title_mappings AS mapping
    SET source_title_id = fix.new_url,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL,
        updated_at = now()
    WHERE mapping.title_id = fix.title_id
      AND mapping.source_key = fix.source_key
      AND mapping.source_title_id IN (fix.old_url, fix.new_url);
    GET DIAGNOSTICS changed_mappings = ROW_COUNT;

    IF changed_mappings <> 1 THEN
        RAISE EXCEPTION
            'Issue %: expected one mapping update, changed %',
            fix.issue_number,
            changed_mappings;
    END IF;

    DELETE FROM mwx_catalog_candidates AS old_candidate
    WHERE old_candidate.source_key = fix.source_key
      AND old_candidate.source_title_id = fix.old_url
      AND EXISTS (
          SELECT 1
          FROM mwx_catalog_candidates AS new_candidate
          WHERE new_candidate.source_key = fix.source_key
            AND new_candidate.source_title_id = fix.new_url
      );

    UPDATE mwx_catalog_candidates AS candidate
    SET source_title_id = fix.new_url,
        title_id = fix.title_id,
        state = 'imported',
        error = NULL,
        updated_at = now()
    WHERE candidate.source_key = fix.source_key
      AND candidate.source_title_id IN (fix.old_url, fix.new_url);

    UPDATE titles AS title
    SET rating_seed_source_url = fix.new_url
    WHERE title.id = fix.title_id
      AND title.rating_seed_source_url = fix.old_url;

    RAISE NOTICE
        'Issue % moved % title %: 1 mapping updated, % release(s) migrated',
        fix.issue_number,
        fix.source_key,
        fix.title_id,
        moved_releases;
END $$;

CREATE TEMP TABLE parser_issue_retirement (
    issue_number integer PRIMARY KEY,
    title_id integer NOT NULL,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    reason text NOT NULL,
    UNIQUE (title_id, source_key),
    UNIQUE (source_key, source_title_id)
) ON COMMIT DROP;

INSERT INTO parser_issue_retirement (
    issue_number, title_id, source_key, source_title_id, reason
) VALUES (
    561,
    12007,
    'mwx-mangahere',
    'https://www.mangahere.cc/manga/kobayashi_san_chi_no_maid_dragon/',
    'Source title page returns HTTP 404; the delete-prefixed placeholder has no chapter list'
);

DO $$
DECLARE
    retirement parser_issue_retirement%ROWTYPE;
    mapping_count integer;
    exact_mapping_count integer;
    available_releases integer;
    alternative_releases integer;
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    SELECT * INTO STRICT retirement FROM parser_issue_retirement;

    SELECT count(*),
           count(*) FILTER (
               WHERE source_title_id = retirement.source_title_id
           )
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

    IF mapping_count > 0
       AND (mapping_count <> 1 OR exact_mapping_count <> 1) THEN
        RAISE EXCEPTION
            'Issue %: unexpected % mappings for title %: total %, exact %',
            retirement.issue_number,
            retirement.source_key,
            retirement.title_id,
            mapping_count,
            exact_mapping_count;
    END IF;

    IF mapping_count = 0 AND available_releases > 0 THEN
        RAISE EXCEPTION
            'Issue %: title % has no % mapping but still has % available release(s)',
            retirement.issue_number,
            retirement.title_id,
            retirement.source_key,
            available_releases;
    END IF;

    SELECT count(*)
    INTO alternative_releases
    FROM source_releases AS release
    JOIN logical_chapters AS chapter
      ON chapter.id = release.logical_chapter_id
    WHERE chapter.title_id = retirement.title_id
      AND release.source_key <> retirement.source_key
      AND release.is_available;

    IF mapping_count = 1 AND alternative_releases = 0 THEN
        RAISE EXCEPTION
            'Issue %: title % has no available release outside %',
            retirement.issue_number,
            retirement.title_id,
            retirement.source_key;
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
      AND source_title_id = retirement.source_title_id;
    GET DIAGNOSTICS removed_mappings = ROW_COUNT;

    IF mapping_count = 1 AND removed_mappings <> 1 THEN
        RAISE EXCEPTION
            'Issue %: expected one % mapping for title %, removed %',
            retirement.issue_number,
            retirement.source_key,
            retirement.title_id,
            removed_mappings;
    END IF;

    UPDATE mwx_catalog_candidates
    SET state = 'failed',
        error = retirement.reason,
        updated_at = now()
    WHERE source_key = retirement.source_key
      AND source_title_id = retirement.source_title_id;

    UPDATE titles
    SET rating_seed = NULL,
        rating_seed_count = 0,
        rating_seed_source = NULL,
        rating_seed_source_url = NULL,
        rating_seed_checked_at = NULL
    WHERE id = retirement.title_id
      AND rating_seed_source_url = retirement.source_title_id;

    RAISE NOTICE
        'Issue % retired % title %: % mapping(s) removed, % release(s) hidden',
        retirement.issue_number,
        retirement.source_key,
        retirement.title_id,
        removed_mappings,
        hidden_releases;
END $$;

DO $$
DECLARE
    fix parser_issue_link_fix%ROWTYPE;
    retirement parser_issue_retirement%ROWTYPE;
BEGIN
    SELECT * INTO STRICT fix FROM parser_issue_link_fix;
    SELECT * INTO STRICT retirement FROM parser_issue_retirement;

    IF EXISTS (
        SELECT 1
        FROM source_title_mappings
        WHERE title_id = fix.title_id
          AND source_key = fix.source_key
          AND source_title_id = fix.old_url
    ) OR EXISTS (
        SELECT 1
        FROM source_releases AS release
        JOIN logical_chapters AS chapter
          ON chapter.id = release.logical_chapter_id
        WHERE chapter.title_id = fix.title_id
          AND release.source_key = fix.source_key
          AND left(release.source_chapter_id, length(fix.old_url)) = fix.old_url
    ) THEN
        RAISE EXCEPTION
            'Issue %: old % identity remains after repair',
            fix.issue_number,
            fix.source_key;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM source_title_mappings
        WHERE title_id = fix.title_id
          AND source_key = fix.source_key
          AND source_title_id = fix.new_url
          AND chapter_refresh_error IS NULL
          AND chapter_refresh_failed_at IS NULL
    ) THEN
        RAISE EXCEPTION
            'Issue %: repaired mapping is missing or still failed',
            fix.issue_number;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM source_title_mappings
        WHERE title_id = retirement.title_id
          AND source_key = retirement.source_key
    ) OR EXISTS (
        SELECT 1
        FROM source_releases AS release
        JOIN logical_chapters AS chapter
          ON chapter.id = release.logical_chapter_id
        WHERE chapter.title_id = retirement.title_id
          AND release.source_key = retirement.source_key
          AND release.is_available
    ) THEN
        RAISE EXCEPTION
            'Issue %: retirement postcondition failed for title %/%',
            retirement.issue_number,
            retirement.title_id,
            retirement.source_key;
    END IF;
END $$;

SELECT fix.issue_number,
       fix.title_id,
       fix.source_key,
       mapping.source_title_id,
       mapping.chapter_refresh_error,
       count(release.id) FILTER (
           WHERE left(release.source_chapter_id, length(fix.new_url)) = fix.new_url
       ) AS migrated_releases,
       count(release.id) FILTER (
           WHERE left(release.source_chapter_id, length(fix.old_url)) = fix.old_url
       ) AS stale_releases
FROM parser_issue_link_fix AS fix
JOIN source_title_mappings AS mapping
  ON mapping.title_id = fix.title_id
 AND mapping.source_key = fix.source_key
LEFT JOIN logical_chapters AS chapter
  ON chapter.title_id = fix.title_id
LEFT JOIN source_releases AS release
  ON release.logical_chapter_id = chapter.id
 AND release.source_key = fix.source_key
GROUP BY fix.issue_number,
         fix.title_id,
         fix.source_key,
         mapping.source_title_id,
         mapping.chapter_refresh_error;

SELECT retirement.issue_number,
       retirement.title_id,
       retirement.source_key,
       count(mapping.id) AS remaining_mappings,
       count(release.id) FILTER (
           WHERE release.is_available
       ) AS available_releases
FROM parser_issue_retirement AS retirement
LEFT JOIN source_title_mappings AS mapping
  ON mapping.title_id = retirement.title_id
 AND mapping.source_key = retirement.source_key
LEFT JOIN logical_chapters AS chapter
  ON chapter.title_id = retirement.title_id
LEFT JOIN source_releases AS release
  ON release.logical_chapter_id = chapter.id
 AND release.source_key = retirement.source_key
GROUP BY retirement.issue_number,
         retirement.title_id,
         retirement.source_key;

COMMIT;
