\set ON_ERROR_STOP on

BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
DECLARE
    manga_source constant text := 'mwx-mangatown';
    retired_url constant text := 'https://www.mangatown.com/manga/sekai_saikyou_no_kishi_wa_kanarazu_shinu_heroine_wo_sukuu_tame_isekai_demo_saikyou_no_kishi_to_naru_/';
    old_url constant text := 'https://www.mangatown.com/manga/the_poison_king_now_that_i_ve_gained_ultimate_power_the_bewitching_beauties_in_my_harem_can_t_get_en/';
    new_url constant text := 'https://sso.mangatown.com/manga/the_poison_king_now_that_i_ve_gained_ultimate_power_the_bewitching_beauties_in_my_harem_can_t_get_enough_of_me/';
    retired_links text[];
    poison_links text[];
    retired integer;
    moved integer;
BEGIN
    IF (SELECT count(*) FROM titles WHERE id IN (71313, 104592)) <> 2 THEN
        RAISE EXCEPTION 'Expected both MangaLibre titles to exist';
    END IF;

    PERFORM id FROM source_title_mappings
    WHERE source_key = manga_source
      AND (title_id IN (71313, 104592) OR source_title_id IN (retired_url, old_url, new_url))
    ORDER BY id FOR UPDATE;

    SELECT ARRAY(SELECT source_title_id FROM source_title_mappings
                 WHERE source_key = manga_source AND title_id = 71313)
    INTO retired_links;
    SELECT ARRAY(SELECT source_title_id FROM source_title_mappings
                 WHERE source_key = manga_source AND title_id = 104592)
    INTO poison_links;

    IF retired_links NOT IN (ARRAY[]::text[], ARRAY[retired_url])
       OR poison_links NOT IN (ARRAY[old_url], ARRAY[new_url]) THEN
        RAISE EXCEPTION 'Unexpected MangaTown mappings: 71313 %, 104592 %', retired_links, poison_links;
    END IF;

    IF EXISTS (
        SELECT 1 FROM source_title_mappings
        WHERE source_key = manga_source
          AND ((source_title_id = retired_url AND title_id <> 71313)
               OR (source_title_id IN (old_url, new_url) AND title_id <> 104592))
    ) THEN
        RAISE EXCEPTION 'A MangaTown URL belongs to another title';
    END IF;

    IF EXISTS (
        SELECT 1 FROM source_releases AS r
        JOIN logical_chapters AS c ON c.id = r.logical_chapter_id
        WHERE r.source_key = manga_source AND r.is_available
          AND (c.title_id = 71313 OR (c.title_id = 104592 AND poison_links = ARRAY[old_url]))
    ) THEN
        RAISE EXCEPTION 'Found unexpected available MangaTown releases; review before repairing';
    END IF;

    UPDATE source_title_mappings
    SET source_title_id = new_url,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL
    WHERE title_id = 104592 AND source_key = manga_source AND source_title_id = old_url;
    GET DIAGNOSTICS moved = ROW_COUNT;

    DELETE FROM source_title_mappings
    WHERE title_id = 71313 AND source_key = manga_source AND source_title_id = retired_url;
    GET DIAGNOSTICS retired = ROW_COUNT;

    IF moved <> (CASE WHEN poison_links = ARRAY[old_url] THEN 1 ELSE 0 END)
       OR retired <> cardinality(retired_links) THEN
        RAISE EXCEPTION 'Unexpected repair counts: moved %, retired %', moved, retired;
    END IF;

    UPDATE mwx_catalog_candidates
    SET state = 'failed',
        error = 'MangaTown redirects this obsolete title URL to search',
        updated_at = now()
    WHERE source_key = manga_source AND source_title_id IN (retired_url, old_url)
      AND (state, error) IS DISTINCT FROM
          ('failed', 'MangaTown redirects this obsolete title URL to search');

    RAISE NOTICE 'MangaTown: moved % mapping(s) for 104592, retired % for 71313', moved, retired;
END $$;

SELECT t.id AS title_id, m.source_title_id, m.chapter_refresh_error
FROM titles AS t
LEFT JOIN source_title_mappings AS m ON m.title_id = t.id AND m.source_key = 'mwx-mangatown'
WHERE t.id IN (71313, 104592)
ORDER BY t.id;

COMMIT;
