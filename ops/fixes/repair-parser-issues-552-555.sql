\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE parser_issue_retirements (
    issue_number integer NOT NULL UNIQUE,
    title_id integer NOT NULL,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    reason text NOT NULL,
    PRIMARY KEY (title_id, source_key),
    UNIQUE (source_key, source_title_id)
) ON COMMIT DROP;

INSERT INTO parser_issue_retirements (
    issue_number, title_id, source_key, source_title_id, reason
) VALUES
    (
        552,
        11718,
        'mwx-mangatown',
        'https://www.mangatown.com/manga/black_clover/',
        'Source title page permanently returns HTTP 404'
    ),
    (
        554,
        389,
        'mwx-mangatown',
        'https://www.mangatown.com/manga/shingeki_no_kyojin/',
        'Source title page permanently returns HTTP 404'
    ),
    (
        555,
        389,
        'mwx-mangahere',
        'https://www.mangahere.cc/manga/shingeki_no_kyojin/',
        'Source title page permanently returns HTTP 404'
    );

DO $$
DECLARE
    retirement record;
    mapping_count integer;
    exact_mapping_count integer;
    available_releases integer;
    alternative_releases integer;
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    FOR retirement IN
        SELECT * FROM parser_issue_retirements
        ORDER BY issue_number
    LOOP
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
    END LOOP;
END $$;

DO $$
DECLARE
    invalid_targets text;
BEGIN
    SELECT string_agg(
        retirement.issue_number || ':' || retirement.title_id || '/' ||
        retirement.source_key,
        ', ' ORDER BY retirement.issue_number
    )
    INTO invalid_targets
    FROM parser_issue_retirements AS retirement
    WHERE EXISTS (
        SELECT 1
        FROM source_title_mappings AS mapping
        WHERE mapping.title_id = retirement.title_id
          AND mapping.source_key = retirement.source_key
    ) OR EXISTS (
        SELECT 1
        FROM source_releases AS release
        JOIN logical_chapters AS chapter
          ON chapter.id = release.logical_chapter_id
        WHERE chapter.title_id = retirement.title_id
          AND release.source_key = retirement.source_key
          AND release.is_available
    );

    IF invalid_targets IS NOT NULL THEN
        RAISE EXCEPTION 'Retirement postcondition failed for %', invalid_targets;
    END IF;
END $$;

SELECT retirement.issue_number,
       retirement.title_id,
       retirement.source_key,
       count(mapping.id) AS remaining_mappings,
       count(release.id) FILTER (
           WHERE release.is_available
       ) AS available_releases
FROM parser_issue_retirements AS retirement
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
         retirement.source_key
ORDER BY retirement.issue_number;

COMMIT;
