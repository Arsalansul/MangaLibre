\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    title_id_value constant integer := 44740;
    source_key_value constant text := 'mwx-mangapoisk';
    old_url constant text := 'https://mangapoisk.me/manga/i-became-the-younger-sister-of-a-regretful-obsessive-male-lead-1-abs3Hyc';
    new_url constant text := 'https://mangapoisk.me/manga/i-became-the-younger-sister-of-a-regretful-obsessive-male-lead-1-abs3bBS';
    changed integer;
BEGIN
    DELETE FROM mwx_catalog_candidates AS candidate
    WHERE candidate.source_key = source_key_value
      AND candidate.source_title_id = new_url
      AND EXISTS (
          SELECT 1 FROM mwx_catalog_candidates AS old_candidate
          WHERE old_candidate.source_key = source_key_value
            AND old_candidate.source_title_id = old_url
      );

    UPDATE source_title_mappings
    SET source_title_id = new_url,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL,
        updated_at = now()
    WHERE title_id = title_id_value
      AND source_key = source_key_value
      AND source_title_id IN (old_url, new_url);
    GET DIAGNOSTICS changed = ROW_COUNT;

    IF changed = 0 THEN
        RAISE EXCEPTION 'MangaPoisk mapping for title % was not found', title_id_value;
    END IF;

    UPDATE source_releases AS release
    SET source_chapter_id = new_url
            || substring(release.source_chapter_id FROM length(old_url) + 1),
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = title_id_value
      AND release.source_key = source_key_value
      AND release.source_chapter_id LIKE old_url || '/chapter/%';

    UPDATE mwx_catalog_candidates
    SET source_title_id = new_url,
        state = 'imported',
        error = NULL,
        updated_at = now()
    WHERE source_key = source_key_value
      AND source_title_id = old_url;

    UPDATE titles
    SET rating_seed_source_url = new_url
    WHERE id = title_id_value
      AND rating_seed_source = 'MangaPoisk'
      AND rating_seed_source_url = old_url;
END $$;

DO $$
DECLARE
    item record;
    hidden_releases integer := 0;
    removed_mappings integer := 0;
    affected integer;
BEGIN
    FOR item IN
        SELECT * FROM (VALUES
            (112248, 'https://hentai2read.com/mother+and+daughter_eater/'),
            (130412, 'https://hentai2read.com/a_doujin_of_nothing+_but_yuukarin_and_feet/'),
            (143752, 'https://hentai2read.com/wanna+visit_the_hot_springs_mister/'),
            (146246, 'https://hentai2read.com/dick+fight_island/')
        ) AS retired(title_id, dead_url)
    LOOP
        UPDATE source_releases AS release
        SET is_available = false,
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = item.title_id
          AND release.source_key = 'mwx-hentai2read'
          AND release.is_available;
        GET DIAGNOSTICS affected = ROW_COUNT;
        hidden_releases := hidden_releases + affected;

        DELETE FROM source_title_mappings
        WHERE title_id = item.title_id
          AND source_key = 'mwx-hentai2read'
          AND source_title_id = item.dead_url;
        GET DIAGNOSTICS affected = ROW_COUNT;
        removed_mappings := removed_mappings + affected;

        UPDATE mwx_catalog_candidates
        SET state = 'failed',
            error = 'Hentai2Read title page permanently returns HTTP 404',
            updated_at = now()
        WHERE source_key = 'mwx-hentai2read'
          AND source_title_id = item.dead_url;

        UPDATE titles
        SET rating_seed = NULL,
            rating_seed_count = 0,
            rating_seed_source = NULL,
            rating_seed_source_url = NULL,
            rating_seed_checked_at = NULL
        WHERE id = item.title_id
          AND rating_seed_source = 'Hentai2Read'
          AND rating_seed_source_url = item.dead_url;
    END LOOP;

    RAISE NOTICE 'Retired Hentai2Read mappings: %, hidden releases: %',
        removed_mappings, hidden_releases;
END $$;

COMMIT;
