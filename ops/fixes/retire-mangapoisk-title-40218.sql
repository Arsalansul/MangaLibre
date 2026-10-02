\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    dead_url constant text := 'https://mangapoisk.me/manga/white-dragon-duke-pendragon';
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    UPDATE source_releases AS release
    SET is_available = false,
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = 40218
      AND release.source_key = 'mwx-mangapoisk'
      AND release.is_available;
    GET DIAGNOSTICS hidden_releases = ROW_COUNT;

    DELETE FROM source_title_mappings
    WHERE title_id = 40218
      AND source_key = 'mwx-mangapoisk'
      AND source_title_id = dead_url;
    GET DIAGNOSTICS removed_mappings = ROW_COUNT;

    UPDATE mwx_catalog_candidates
    SET state = 'failed',
        error = 'MangaPoisk title page permanently returns HTTP 404',
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND source_title_id = dead_url;

    RAISE NOTICE 'MangaPoisk title 40218 retired: % mapping(s) removed, % release(s) hidden',
        removed_mappings, hidden_releases;
END $$;

COMMIT;
