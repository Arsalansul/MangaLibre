\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE source_retirement (
    title_id integer PRIMARY KEY,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    reason text NOT NULL,
    UNIQUE (source_key, source_title_id)
) ON COMMIT DROP;

INSERT INTO source_retirement VALUES (
    38,
    'mwx-mangatown',
    'https://www.mangatown.com/manga/one_piece/',
    'MangaTown reports One Piece as licensed and unavailable; the title page now returns HTTP 404'
);

DO $$
DECLARE
    target source_retirement%ROWTYPE;
    mapping_count integer;
    exact_mapping_count integer;
    available_releases integer;
    alternative_releases integer;
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    SELECT * INTO STRICT target FROM source_retirement;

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
            'Title %: unexpected % mappings: total %, exact %',
            target.title_id, target.source_key,
            mapping_count, exact_mapping_count;
    END IF;

    IF mapping_count = 0 AND available_releases > 0 THEN
        RAISE EXCEPTION
            'Title %: no % mapping but % available release(s) remain',
            target.title_id, target.source_key, available_releases;
    END IF;

    IF mapping_count = 1 AND alternative_releases = 0 THEN
        RAISE EXCEPTION
            'Title %: no available release outside %',
            target.title_id, target.source_key;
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
            'Title %: expected one % mapping removal, removed %',
            target.title_id, target.source_key, removed_mappings;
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
        'Retired % title %: % mapping(s) removed, % release(s) hidden; % alternative release(s) remain',
        target.source_key, target.title_id,
        removed_mappings, hidden_releases, alternative_releases;
END $$;

DO $$
DECLARE
    target source_retirement%ROWTYPE;
BEGIN
    SELECT * INTO STRICT target FROM source_retirement;

    IF EXISTS (
        SELECT 1 FROM source_title_mappings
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
            'Retirement postcondition failed for title %/%',
            target.title_id, target.source_key;
    END IF;
END $$;

SELECT target.title_id,
       target.source_key,
       count(DISTINCT mapping.id) AS remaining_mappings,
       count(DISTINCT release.id) FILTER (
           WHERE release.is_available
       ) AS available_source_releases,
       count(DISTINCT alternative.id) FILTER (
           WHERE alternative.is_available
       ) AS alternative_releases
FROM source_retirement AS target
LEFT JOIN source_title_mappings AS mapping
  ON mapping.title_id = target.title_id
 AND mapping.source_key = target.source_key
LEFT JOIN logical_chapters AS chapter
  ON chapter.title_id = target.title_id
LEFT JOIN source_releases AS release
  ON release.logical_chapter_id = chapter.id
 AND release.source_key = target.source_key
LEFT JOIN source_releases AS alternative
  ON alternative.logical_chapter_id = chapter.id
 AND alternative.source_key <> target.source_key
GROUP BY target.title_id, target.source_key;

COMMIT;
