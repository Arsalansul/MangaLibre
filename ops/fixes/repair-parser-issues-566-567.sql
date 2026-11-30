\set ON_ERROR_STOP on

BEGIN;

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
) VALUES
    (
        566,
        69652,
        'mwx-mangahere',
        'https://www.mangahere.cc/manga/absolute_regression/',
        'Source title page returns HTTP 404 while current MangaHere titles remain available'
    ),
    (
        567,
        69652,
        'mwx-mangatown',
        'https://www.mangatown.com/manga/absolute_regression/',
        'Source title page returns HTTP 404 while current MangaTown titles remain available'
    );

DO $$
DECLARE
    target parser_issue_retirement%ROWTYPE;
    mapping_count integer;
    exact_mapping_count integer;
    available_releases integer;
    alternative_releases integer;
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    FOR target IN
        SELECT * FROM parser_issue_retirement ORDER BY issue_number
    LOOP
        SELECT count(*),
               count(*) FILTER (WHERE source_title_id = target.source_title_id)
        INTO mapping_count, exact_mapping_count
        FROM source_title_mappings
        WHERE title_id = target.title_id
          AND source_key = target.source_key;

        SELECT count(*) FILTER (WHERE release.source_key = target.source_key),
               count(*) FILTER (WHERE release.source_key <> target.source_key)
        INTO available_releases, alternative_releases
        FROM source_releases AS release
        JOIN logical_chapters AS chapter
          ON chapter.id = release.logical_chapter_id
        WHERE chapter.title_id = target.title_id
          AND release.is_available;

        IF mapping_count > 0
           AND (mapping_count <> 1 OR exact_mapping_count <> 1) THEN
            RAISE EXCEPTION
                'Issue %: unexpected % mappings for title %: total %, exact %',
                target.issue_number,
                target.source_key,
                target.title_id,
                mapping_count,
                exact_mapping_count;
        END IF;

        IF mapping_count = 0 AND available_releases > 0 THEN
            RAISE EXCEPTION
                'Issue %: no % mapping but % available release(s) remain',
                target.issue_number,
                target.source_key,
                available_releases;
        END IF;

        IF mapping_count = 1 AND alternative_releases = 0 THEN
            RAISE EXCEPTION
                'Issue %: title % has no available release outside %',
                target.issue_number,
                target.title_id,
                target.source_key;
        END IF;

        UPDATE source_releases AS release
        SET is_available = false,
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = target.title_id
          AND release.source_key = target.source_key
          AND release.is_available;
        GET DIAGNOSTICS hidden_releases = ROW_COUNT;

        DELETE FROM source_title_mappings
        WHERE title_id = target.title_id
          AND source_key = target.source_key
          AND source_title_id = target.source_title_id;
        GET DIAGNOSTICS removed_mappings = ROW_COUNT;

        IF mapping_count = 1 AND removed_mappings <> 1 THEN
            RAISE EXCEPTION
                'Issue %: expected one % mapping removal, removed %',
                target.issue_number,
                target.source_key,
                removed_mappings;
        END IF;

        UPDATE mwx_catalog_candidates
        SET state = 'failed',
            error = target.reason,
            updated_at = now()
        WHERE source_key = target.source_key
          AND source_title_id = target.source_title_id;

        UPDATE titles
        SET rating_seed = NULL,
            rating_seed_count = 0,
            rating_seed_source = NULL,
            rating_seed_source_url = NULL,
            rating_seed_checked_at = NULL
        WHERE id = target.title_id
          AND rating_seed_source_url = target.source_title_id;

        RAISE NOTICE
            'Issue % retired % title %: % mapping(s) removed, % release(s) hidden; % alternative release(s) remain',
            target.issue_number,
            target.source_key,
            target.title_id,
            removed_mappings,
            hidden_releases,
            alternative_releases;
    END LOOP;
END $$;

DO $$
DECLARE
    target parser_issue_retirement%ROWTYPE;
BEGIN
    FOR target IN
        SELECT * FROM parser_issue_retirement ORDER BY issue_number
    LOOP
        IF EXISTS (
            SELECT 1
            FROM source_title_mappings
            WHERE title_id = target.title_id
              AND source_key = target.source_key
        ) OR EXISTS (
            SELECT 1
            FROM source_releases AS release
            JOIN logical_chapters AS chapter
              ON chapter.id = release.logical_chapter_id
            WHERE chapter.title_id = target.title_id
              AND release.source_key = target.source_key
              AND release.is_available
        ) THEN
            RAISE EXCEPTION
                'Issue %: retirement postcondition failed for title %/%',
                target.issue_number,
                target.title_id,
                target.source_key;
        END IF;

        IF EXISTS (
            SELECT 1
            FROM mwx_catalog_candidates
            WHERE source_key = target.source_key
              AND source_title_id = target.source_title_id
              AND (state <> 'failed' OR error IS NULL)
        ) THEN
            RAISE EXCEPTION
                'Issue %: catalogue candidate was not marked failed',
                target.issue_number;
        END IF;
    END LOOP;
END $$;

SELECT target.issue_number,
       target.title_id,
       target.source_key,
       (
           SELECT count(*)
           FROM source_title_mappings AS mapping
           WHERE mapping.title_id = target.title_id
             AND mapping.source_key = target.source_key
       ) AS remaining_mappings,
       (
           SELECT count(*)
           FROM source_releases AS release
           JOIN logical_chapters AS chapter
             ON chapter.id = release.logical_chapter_id
           WHERE chapter.title_id = target.title_id
             AND release.source_key = target.source_key
             AND release.is_available
       ) AS available_source_releases,
       (
           SELECT count(*)
           FROM source_releases AS release
           JOIN logical_chapters AS chapter
             ON chapter.id = release.logical_chapter_id
           WHERE chapter.title_id = target.title_id
             AND release.source_key <> target.source_key
             AND release.is_available
       ) AS alternative_releases
FROM parser_issue_retirement AS target
ORDER BY target.issue_number;

COMMIT;
