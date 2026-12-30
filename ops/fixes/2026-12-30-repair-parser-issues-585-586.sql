\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TEMP TABLE slime_source_moves (
    issue_number integer PRIMARY KEY,
    source_key text NOT NULL UNIQUE,
    old_url text NOT NULL,
    new_url text NOT NULL,
    old_chapter_prefix text NOT NULL,
    new_chapter_prefix text NOT NULL
) ON COMMIT DROP;

INSERT INTO slime_source_moves VALUES
    (585, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/tensei_shitara_slime_datta_ken/',
     'https://www.mangahere.cc/manga/tensei_shitara_slime_datta_ken_1/',
     'https://m.mangahere.cc/manga/tensei_shitara_slime_datta_ken/',
     'https://m.mangahere.cc/manga/tensei_shitara_slime_datta_ken_1/'),
    (586, 'mwx-mangatown',
     'https://www.mangatown.com/manga/tensei_shitara_slime_datta_ken/',
     'https://sso.mangatown.com/manga/tensei_shitara_slime_datta_ken_1/',
     'https://www.mangatown.com/manga/tensei_shitara_slime_datta_ken/',
     'https://sso.mangatown.com/manga/tensei_shitara_slime_datta_ken_1/');

DO $$
DECLARE
    affected_title constant integer := 12026;
    fix slime_source_moves%ROWTYPE;
    stored_url text;
    moved integer;
BEGIN
    PERFORM id FROM titles WHERE id = affected_title FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Expected title % to exist', affected_title;
    END IF;

    FOR fix IN SELECT * FROM slime_source_moves ORDER BY issue_number LOOP
        SELECT m.source_title_id INTO STRICT stored_url
        FROM source_title_mappings m
        WHERE m.title_id = affected_title AND m.source_key = fix.source_key
        FOR UPDATE;
        IF stored_url NOT IN (fix.old_url, fix.new_url) THEN
            RAISE EXCEPTION 'Issue %: unexpected mapping %', fix.issue_number, stored_url;
        END IF;
        IF EXISTS (
            SELECT 1 FROM source_title_mappings m
            WHERE m.source_key = fix.source_key AND m.source_title_id IN (fix.old_url, fix.new_url)
              AND m.title_id <> affected_title
        ) OR EXISTS (
            SELECT 1 FROM mwx_catalog_candidates c
            WHERE c.source_key = fix.source_key AND c.source_title_id IN (fix.old_url, fix.new_url)
              AND c.title_id <> affected_title
        ) THEN
            RAISE EXCEPTION 'Issue %: source identity already belongs to another title', fix.issue_number;
        END IF;
        IF EXISTS (
            SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
            WHERE c.title_id = affected_title AND r.source_key = fix.source_key AND r.is_available
              AND NOT starts_with(r.source_chapter_id, fix.old_chapter_prefix)
              AND NOT starts_with(r.source_chapter_id, fix.new_chapter_prefix)
        ) THEN
            RAISE EXCEPTION 'Issue %: unexpected active chapter URL', fix.issue_number;
        END IF;

        UPDATE source_releases r
        SET source_chapter_id = fix.new_chapter_prefix
              || substring(r.source_chapter_id FROM length(fix.old_chapter_prefix) + 1),
            updated_at = now()
        FROM logical_chapters c
        WHERE c.id = r.logical_chapter_id AND c.title_id = affected_title
          AND r.source_key = fix.source_key AND starts_with(r.source_chapter_id, fix.old_chapter_prefix);
        GET DIAGNOSTICS moved = ROW_COUNT;

        UPDATE source_title_mappings m
        SET source_title_id = fix.new_url, chapter_refresh_error = NULL,
            chapter_refresh_failed_at = NULL, chapters_refreshed_at = NULL, updated_at = now()
        WHERE m.title_id = affected_title AND m.source_key = fix.source_key
          AND m.source_title_id = fix.old_url;

        DELETE FROM mwx_catalog_candidates old
        WHERE old.source_key = fix.source_key AND old.source_title_id = fix.old_url
          AND EXISTS (SELECT 1 FROM mwx_catalog_candidates new
                      WHERE new.source_key = fix.source_key AND new.source_title_id = fix.new_url);
        UPDATE mwx_catalog_candidates c
        SET source_title_id = fix.new_url, title_id = affected_title, state = 'imported',
            error = NULL, updated_at = now()
        WHERE c.source_key = fix.source_key AND c.source_title_id IN (fix.old_url, fix.new_url)
          AND (c.source_title_id, c.title_id, c.state, c.error)
              IS DISTINCT FROM (fix.new_url, affected_title, 'imported', NULL::text);

        UPDATE titles SET rating_seed_source_url = fix.new_url
        WHERE id = affected_title AND rating_seed_source_url = fix.old_url;
        RAISE NOTICE 'Issue %: migrated % release(s)', fix.issue_number, moved;
    END LOOP;
END $$;

SELECT f.issue_number, m.source_title_id, m.chapter_refresh_error,
       count(r.id) FILTER (WHERE starts_with(r.source_chapter_id, f.new_chapter_prefix)) AS current_releases,
       count(r.id) FILTER (WHERE starts_with(r.source_chapter_id, f.old_chapter_prefix)) AS stale_releases
FROM slime_source_moves f
JOIN source_title_mappings m ON m.title_id = 12026 AND m.source_key = f.source_key
LEFT JOIN logical_chapters c ON c.title_id = m.title_id
LEFT JOIN source_releases r ON r.logical_chapter_id = c.id AND r.source_key = f.source_key
GROUP BY f.issue_number, m.source_title_id, m.chapter_refresh_error
ORDER BY f.issue_number;

COMMIT;
