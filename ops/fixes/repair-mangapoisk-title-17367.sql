\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    old_url constant text := 'https://mangapoisk.me/manga/reincarnated-as-a-dragon-s-egg-let-s-aim-to-be-the-strongest-abs3uxa';
    new_url constant text := 'https://mangapoisk.me/manga/reincarnated-as-a-dragon-s-egg-let-s-aim-to-be-the-strongest-abs3orG';
    changed integer;
BEGIN
    DELETE FROM mwx_catalog_candidates AS candidate
    WHERE candidate.source_key = 'mwx-mangapoisk'
      AND candidate.source_title_id = new_url
      AND EXISTS (
          SELECT 1
          FROM mwx_catalog_candidates AS old_candidate
          WHERE old_candidate.source_key = 'mwx-mangapoisk'
            AND old_candidate.source_title_id = old_url
      );

    UPDATE source_title_mappings
    SET source_title_id = new_url,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL,
        updated_at = now()
    WHERE title_id = 17367
      AND source_key = 'mwx-mangapoisk'
      AND source_title_id IN (old_url, new_url);
    GET DIAGNOSTICS changed = ROW_COUNT;

    IF changed = 0 THEN
        RAISE EXCEPTION 'MangaPoisk mapping for title 17367 was not found';
    END IF;

    UPDATE source_releases AS release
    SET source_chapter_id = new_url
            || substring(release.source_chapter_id FROM length(old_url) + 1),
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = 17367
      AND release.source_key = 'mwx-mangapoisk'
      AND release.source_chapter_id LIKE old_url || '/chapter/%';

    UPDATE mwx_catalog_candidates
    SET source_title_id = new_url,
        error = NULL,
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND source_title_id = old_url;

    UPDATE titles
    SET rating_seed_source_url = new_url
    WHERE id = 17367
      AND rating_seed_source = 'MangaPoisk'
      AND rating_seed_source_url = old_url;

    RAISE NOTICE 'MangaPoisk title 17367 now uses %', new_url;
END $$;

COMMIT;
