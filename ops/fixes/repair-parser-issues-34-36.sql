\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    repair record;
    changed integer;
BEGIN
    FOR repair IN
        SELECT * FROM (VALUES
            (
                57013,
                'https://mangapoisk.me/manga/i-m-the-wife-of-the-yandere-second-male-lead-abs3mxx',
                'https://mangapoisk.me/manga/i-m-the-wife-of-the-yandere-second-male-lead-abs3Kpa'
            ),
            (
                74413,
                'https://mangapoisk.me/manga/fated-to-be-loved-by-villains',
                'https://mangapoisk.me/manga/fated-to-be-loved-by-villains-abs38f2'
            )
        ) AS repairs(title_id, old_url, new_url)
    LOOP
        -- A catalogue pass may already have discovered the replacement URL.
        -- Keep the candidate attached to the mapping we are repairing instead
        -- of colliding with it on the source-key/source-id unique constraint.
        DELETE FROM mwx_catalog_candidates AS candidate
        WHERE candidate.source_key = 'mwx-mangapoisk'
          AND candidate.source_title_id = repair.new_url
          AND EXISTS (
              SELECT 1
              FROM mwx_catalog_candidates AS old_candidate
              WHERE old_candidate.source_key = 'mwx-mangapoisk'
                AND old_candidate.source_title_id = repair.old_url
          );

        UPDATE source_title_mappings
        SET source_title_id = repair.new_url,
            chapter_refresh_error = NULL,
            chapter_refresh_failed_at = NULL,
            chapters_refreshed_at = NULL,
            updated_at = now()
        WHERE title_id = repair.title_id
          AND source_key = 'mwx-mangapoisk'
          AND source_title_id IN (repair.old_url, repair.new_url);
        GET DIAGNOSTICS changed = ROW_COUNT;

        IF changed = 0 THEN
            RAISE EXCEPTION 'MangaPoisk mapping for title % was not found', repair.title_id;
        END IF;

        UPDATE source_releases AS release
        SET source_chapter_id = repair.new_url
                || substring(release.source_chapter_id FROM length(repair.old_url) + 1),
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = repair.title_id
          AND release.source_key = 'mwx-mangapoisk'
          AND release.source_chapter_id LIKE repair.old_url || '/chapter/%';

        UPDATE mwx_catalog_candidates
        SET source_title_id = repair.new_url,
            state = 'imported',
            error = NULL,
            updated_at = now()
        WHERE source_key = 'mwx-mangapoisk'
          AND source_title_id = repair.old_url;

        UPDATE titles
        SET rating_seed_source_url = repair.new_url
        WHERE id = repair.title_id
          AND rating_seed_source = 'MangaPoisk'
          AND rating_seed_source_url = repair.old_url;

        RAISE NOTICE 'MangaPoisk title % now uses %', repair.title_id, repair.new_url;
    END LOOP;
END $$;

DO $$
DECLARE
    title_id_value constant integer := 147961;
    source_key_value constant text := 'mwx-hentai2read';
    dead_url constant text := 'https://hentai2read.com/my_black+rose_princess/';
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    UPDATE source_releases AS release
    SET is_available = false,
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = title_id_value
      AND release.source_key = source_key_value
      AND release.is_available;
    GET DIAGNOSTICS hidden_releases = ROW_COUNT;

    DELETE FROM source_title_mappings
    WHERE title_id = title_id_value
      AND source_key = source_key_value
      AND source_title_id = dead_url;
    GET DIAGNOSTICS removed_mappings = ROW_COUNT;

    UPDATE mwx_catalog_candidates
    SET state = 'failed',
        error = 'Hentai2Read title page permanently returns HTTP 404',
        updated_at = now()
    WHERE source_key = source_key_value
      AND source_title_id = dead_url;

    UPDATE titles
    SET rating_seed = NULL,
        rating_seed_count = 0,
        rating_seed_source = NULL,
        rating_seed_source_url = NULL,
        rating_seed_checked_at = NULL
    WHERE id = title_id_value
      AND rating_seed_source = 'Hentai2Read'
      AND rating_seed_source_url = dead_url;

    RAISE NOTICE 'Hentai2Read title % retired: % mapping(s) removed, % release(s) hidden',
        title_id_value, removed_mappings, hidden_releases;
END $$;

COMMIT;
