\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    title_id_value constant integer := 79501;
    source_key_value constant text := 'mwx-mangapoisk';
    old_url constant text := 'https://mangapoisk.me/manga/the-iron-blooded-necromancer-has-returned-abs3cul';
    new_url constant text := 'https://mangapoisk.me/manga/the-iron-blooded-necromancer-has-returned-abs3vvJ';
    changed integer;
BEGIN
    DELETE FROM mwx_catalog_candidates AS candidate
    WHERE candidate.source_key = source_key_value
      AND candidate.source_title_id = new_url
      AND EXISTS (
          SELECT 1
          FROM mwx_catalog_candidates AS old_candidate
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

    IF changed <> 1 THEN
        RAISE EXCEPTION 'Expected one MangaPoisk mapping for title %, changed %',
            title_id_value, changed;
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

    RAISE NOTICE 'MangaPoisk title % now uses %', title_id_value, new_url;
END $$;

COMMIT;
