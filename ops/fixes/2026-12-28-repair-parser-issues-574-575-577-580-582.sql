\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TEMP TABLE retired_parser_sources (
    issue_number integer PRIMARY KEY,
    title_id integer NOT NULL,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    UNIQUE (title_id, source_key)
) ON COMMIT DROP;

INSERT INTO retired_parser_sources VALUES
    (574, 18646, 'mwx-mangatown', 'https://www.mangatown.com/manga/jishou_akuyaku_reijou_na_konyakusha_no_kansatsu_kiroku/'),
    (575, 18646, 'mwx-mangahere', 'https://www.mangahere.cc/manga/jishou_akuyaku_reijou_na_konyakusha_no_kansatsu_kiroku/'),
    (577, 34785, 'mwx-mangahere', 'https://www.mangahere.cc/manga/mercenary_enrollment/'),
    (580, 11718, 'mwx-mangahere', 'https://www.mangahere.cc/manga/black_clover/'),
    (581, 12093, 'mwx-mangatown', 'https://www.mangatown.com/manga/dragon_ball_super/'),
    (582, 12093, 'mwx-mangahere', 'https://www.mangahere.cc/manga/dragon_ball_super/');

DO $$
DECLARE
    target retired_parser_sources%ROWTYPE;
    stored_url text;
    stored_error text;
    hidden integer;
    removed integer;
    reason constant text := 'Title and sampled chapter URLs return HTTP 404';
BEGIN
    PERFORM id FROM titles
    WHERE id IN (SELECT title_id FROM retired_parser_sources)
    ORDER BY id FOR UPDATE;
    IF (SELECT count(*) FROM titles WHERE id IN (SELECT title_id FROM retired_parser_sources))
       <> (SELECT count(DISTINCT title_id) FROM retired_parser_sources) THEN
        RAISE EXCEPTION 'One or more target titles are missing';
    END IF;

    IF EXISTS (
        SELECT 1 FROM (SELECT DISTINCT title_id FROM retired_parser_sources) t
        WHERE NOT EXISTS (
            SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
            WHERE c.title_id = t.title_id AND r.is_available
              AND NOT EXISTS (
                  SELECT 1 FROM retired_parser_sources s
                  WHERE s.title_id = c.title_id AND s.source_key = r.source_key
              )
        )
    ) THEN
        RAISE EXCEPTION 'At least one target title has no available release from another source';
    END IF;

    FOR target IN SELECT * FROM retired_parser_sources ORDER BY issue_number LOOP
        SELECT m.source_title_id, m.chapter_refresh_error INTO stored_url, stored_error
        FROM source_title_mappings m
        WHERE m.title_id = target.title_id AND m.source_key = target.source_key
        FOR UPDATE;

        IF stored_url IS NOT NULL AND (
            stored_url <> target.source_title_id OR strpos(coalesce(stored_error, ''), '404') = 0
        ) THEN
            RAISE EXCEPTION 'Issue %: mapping or refresh failure has changed', target.issue_number;
        END IF;
        IF EXISTS (
            SELECT 1 FROM source_title_mappings m
            WHERE m.source_key = target.source_key AND m.source_title_id = target.source_title_id
              AND m.title_id <> target.title_id
        ) THEN
            RAISE EXCEPTION 'Issue %: URL belongs to another title', target.issue_number;
        END IF;

        IF stored_url IS NULL AND EXISTS (
            SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
            WHERE c.title_id = target.title_id AND r.source_key = target.source_key AND r.is_available
        ) THEN
            RAISE EXCEPTION 'Issue %: available releases exist without the expected mapping', target.issue_number;
        END IF;

        UPDATE source_releases r
        SET is_available = false, updated_at = now()
        FROM logical_chapters c
        WHERE c.id = r.logical_chapter_id AND c.title_id = target.title_id
          AND r.source_key = target.source_key AND r.is_available;
        GET DIAGNOSTICS hidden = ROW_COUNT;

        DELETE FROM source_title_mappings m
        WHERE m.title_id = target.title_id AND m.source_key = target.source_key
          AND m.source_title_id = target.source_title_id;
        GET DIAGNOSTICS removed = ROW_COUNT;
        IF removed <> (CASE WHEN stored_url IS NULL THEN 0 ELSE 1 END) THEN
            RAISE EXCEPTION 'Issue %: unexpected mapping removal count %', target.issue_number, removed;
        END IF;

        UPDATE mwx_catalog_candidates c
        SET state = 'failed', error = reason, updated_at = now()
        WHERE c.source_key = target.source_key AND c.source_title_id = target.source_title_id
          AND (c.title_id IS NULL OR c.title_id = target.title_id)
          AND (c.state, c.error) IS DISTINCT FROM ('failed', reason);

        RAISE NOTICE 'Issue %: removed % mapping(s), hid % release(s)',
            target.issue_number, removed, hidden;
    END LOOP;

    IF EXISTS (
        SELECT 1 FROM retired_parser_sources t JOIN source_title_mappings m
          ON m.title_id = t.title_id AND m.source_key = t.source_key
    ) OR EXISTS (
        SELECT 1 FROM retired_parser_sources t JOIN logical_chapters c ON c.title_id = t.title_id
        JOIN source_releases r ON r.logical_chapter_id = c.id AND r.source_key = t.source_key
        WHERE r.is_available
    ) THEN
        RAISE EXCEPTION 'Retired sources still have mappings or available releases';
    END IF;
END $$;

SELECT t.issue_number, t.title_id, t.source_key,
       count(r.id) AS retained_release_rows,
       count(r.id) FILTER (WHERE r.is_available) AS available_releases
FROM retired_parser_sources t
LEFT JOIN logical_chapters c ON c.title_id = t.title_id
LEFT JOIN source_releases r ON r.logical_chapter_id = c.id AND r.source_key = t.source_key
GROUP BY t.issue_number, t.title_id, t.source_key
ORDER BY t.issue_number;

COMMIT;
