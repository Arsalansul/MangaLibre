\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TEMP TABLE manga_source_moves (
    issue_number integer PRIMARY KEY,
    title_id integer NOT NULL,
    source_key text NOT NULL,
    old_url text NOT NULL,
    new_url text NOT NULL,
    old_chapter_prefix text NOT NULL,
    new_chapter_prefix text NOT NULL,
    UNIQUE (title_id, source_key)
) ON COMMIT DROP;

INSERT INTO manga_source_moves VALUES
    (593, 15506, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/yurucamp/',
     'https://www.mangahere.cc/manga/yurucamp_1/',
     'https://m.mangahere.cc/manga/yurucamp/',
     'https://m.mangahere.cc/manga/yurucamp_1/'),
    (594, 15506, 'mwx-mangatown',
     'https://www.mangatown.com/manga/yurucamp/',
     'https://sso.mangatown.com/manga/yurucamp_1/',
     'https://www.mangatown.com/manga/yurucamp/',
     'https://sso.mangatown.com/manga/yurucamp_1/'),
    (598, 39478, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/kaoru_hana_wa_rin_to_saku/',
     'https://www.mangahere.cc/manga/kaoru_hana_wa_rin_to_saku_1/',
     'https://m.mangahere.cc/manga/kaoru_hana_wa_rin_to_saku/',
     'https://m.mangahere.cc/manga/kaoru_hana_wa_rin_to_saku_1/'),
    (599, 17745, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/solo_leveling/',
     'https://www.mangahere.cc/manga/solo_leveling_1/',
     'https://m.mangahere.cc/manga/solo_leveling/',
     'https://m.mangahere.cc/manga/solo_leveling_1/'),
    (600, 30524, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/legend_of_the_northern_blade/',
     'https://www.mangahere.cc/manga/legend_of_the_northern_blade_1/',
     'https://m.mangahere.cc/manga/legend_of_the_northern_blade/',
     'https://m.mangahere.cc/manga/legend_of_the_northern_blade_1/'),
    (601, 22325, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/the_beginning_after_the_end/',
     'https://www.mangahere.cc/manga/the_beginning_after_the_end_1/',
     'https://m.mangahere.cc/manga/the_beginning_after_the_end/',
     'https://m.mangahere.cc/manga/the_beginning_after_the_end_1/');

DO $$
DECLARE
    fix manga_source_moves%ROWTYPE;
    stored_url text;
    moved integer;
BEGIN
    FOR fix IN SELECT * FROM manga_source_moves ORDER BY title_id, source_key LOOP
        PERFORM id FROM titles WHERE id = fix.title_id FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Issue %: expected title % to exist', fix.issue_number, fix.title_id;
        END IF;
        SELECT m.source_title_id INTO STRICT stored_url
        FROM source_title_mappings m
        WHERE m.title_id = fix.title_id AND m.source_key = fix.source_key
        FOR UPDATE;
        IF stored_url NOT IN (fix.old_url, fix.new_url) THEN
            RAISE EXCEPTION 'Issue %: unexpected mapping %', fix.issue_number, stored_url;
        END IF;
        IF EXISTS (
            SELECT 1 FROM source_title_mappings m
            WHERE m.source_key = fix.source_key AND m.source_title_id IN (fix.old_url, fix.new_url)
              AND m.title_id <> fix.title_id
        ) OR EXISTS (
            SELECT 1 FROM mwx_catalog_candidates c
            WHERE c.source_key = fix.source_key AND c.source_title_id IN (fix.old_url, fix.new_url)
              AND c.title_id <> fix.title_id
        ) THEN
            RAISE EXCEPTION 'Issue %: source identity already belongs to another title', fix.issue_number;
        END IF;
        IF EXISTS (
            SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
            WHERE c.title_id = fix.title_id AND r.source_key = fix.source_key AND r.is_available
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
        WHERE c.id = r.logical_chapter_id AND c.title_id = fix.title_id
          AND r.source_key = fix.source_key AND starts_with(r.source_chapter_id, fix.old_chapter_prefix);
        GET DIAGNOSTICS moved = ROW_COUNT;

        UPDATE source_title_mappings m
        SET source_title_id = fix.new_url, chapter_refresh_error = NULL,
            chapter_refresh_failed_at = NULL, chapters_refreshed_at = NULL, updated_at = now()
        WHERE m.title_id = fix.title_id AND m.source_key = fix.source_key
          AND m.source_title_id = fix.old_url;

        DELETE FROM mwx_catalog_candidates old
        WHERE old.source_key = fix.source_key AND old.source_title_id = fix.old_url
          AND EXISTS (SELECT 1 FROM mwx_catalog_candidates new
                      WHERE new.source_key = fix.source_key AND new.source_title_id = fix.new_url);
        UPDATE mwx_catalog_candidates c
        SET source_title_id = fix.new_url, title_id = fix.title_id, state = 'imported',
            error = NULL, updated_at = now()
        WHERE c.source_key = fix.source_key AND c.source_title_id IN (fix.old_url, fix.new_url)
          AND (c.source_title_id, c.title_id, c.state, c.error)
              IS DISTINCT FROM (fix.new_url, fix.title_id, 'imported', NULL::text);

        UPDATE titles SET rating_seed_source_url = fix.new_url
        WHERE id = fix.title_id AND rating_seed_source_url = fix.old_url;
        RAISE NOTICE 'Issue %: migrated % release(s)', fix.issue_number, moved;
    END LOOP;
END $$;

SELECT f.issue_number, f.title_id, m.source_key, m.source_title_id, m.chapter_refresh_error,
       count(r.id) FILTER (WHERE starts_with(r.source_chapter_id, f.new_chapter_prefix)) AS current_releases,
       count(r.id) FILTER (WHERE starts_with(r.source_chapter_id, f.old_chapter_prefix)) AS stale_releases
FROM manga_source_moves f
JOIN source_title_mappings m ON m.title_id = f.title_id AND m.source_key = f.source_key
LEFT JOIN logical_chapters c ON c.title_id = m.title_id
LEFT JOIN source_releases r ON r.logical_chapter_id = c.id AND r.source_key = f.source_key
GROUP BY f.issue_number, f.title_id, m.source_key, m.source_title_id, m.chapter_refresh_error
ORDER BY f.issue_number;

COMMIT;
