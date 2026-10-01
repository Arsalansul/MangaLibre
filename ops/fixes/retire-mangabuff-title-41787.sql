\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    dead_url constant text := 'https://mangabuff.ru/manga/moya-zhena-iz-dinastii-tan';
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    UPDATE source_releases AS release
    SET is_available = false,
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = 41787
      AND release.source_key = 'mwx-mangabuff'
      AND release.is_available;
    GET DIAGNOSTICS hidden_releases = ROW_COUNT;

    DELETE FROM source_title_mappings
    WHERE title_id = 41787
      AND source_key = 'mwx-mangabuff'
      AND source_title_id = dead_url;
    GET DIAGNOSTICS removed_mappings = ROW_COUNT;

    UPDATE mwx_catalog_candidates
    SET state = 'failed',
        error = 'MangaBuff title and chapter pages permanently return HTTP 404',
        updated_at = now()
    WHERE source_key = 'mwx-mangabuff'
      AND source_title_id = dead_url;

    RAISE NOTICE 'MangaBuff title 41787 retired: % mapping(s) removed, % release(s) hidden',
        removed_mappings, hidden_releases;
END $$;

COMMIT;
