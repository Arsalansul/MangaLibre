\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    reverse_old constant text := 'https://mangapoisk.me/manga/reverse-villain-abs3pRn';
    reverse_new constant text := 'https://mangapoisk.me/manga/reverse-villain-abs3Hpb';
    helmut_old constant text := 'https://mangapoisk.me/manga/helmut-the-forsaken-child';
    helmut_new constant text := 'https://mangapoisk.me/manga/helmut-the-forsaken-child-abs3msi';
    buff_dead constant text := 'https://mangabuff.ru/manga/ya-priruchila-princa-monstra';
    changed integer;
BEGIN
    DELETE FROM mwx_catalog_candidates AS candidate
    WHERE candidate.source_key = 'mwx-mangapoisk'
      AND candidate.source_title_id = reverse_new
      AND EXISTS (
          SELECT 1 FROM mwx_catalog_candidates old_candidate
          WHERE old_candidate.source_key = 'mwx-mangapoisk'
            AND old_candidate.source_title_id = reverse_old
      );

    DELETE FROM mwx_catalog_candidates AS candidate
    WHERE candidate.source_key = 'mwx-mangapoisk'
      AND candidate.source_title_id = helmut_new
      AND EXISTS (
          SELECT 1 FROM mwx_catalog_candidates old_candidate
          WHERE old_candidate.source_key = 'mwx-mangapoisk'
            AND old_candidate.source_title_id = helmut_old
      );

    UPDATE source_title_mappings
    SET source_title_id = reverse_new,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL,
        updated_at = now()
    WHERE title_id = 27899
      AND source_key = 'mwx-mangapoisk'
      AND source_title_id IN (reverse_old, reverse_new);
    GET DIAGNOSTICS changed = ROW_COUNT;
    IF changed = 0 THEN
        RAISE EXCEPTION 'MangaPoisk mapping for title 27899 was not found';
    END IF;

    UPDATE source_releases AS release
    SET source_chapter_id = reverse_new || substring(release.source_chapter_id FROM length(reverse_old) + 1),
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = 27899
      AND release.source_key = 'mwx-mangapoisk'
      AND release.source_chapter_id LIKE reverse_old || '/chapter/%';

    UPDATE mwx_catalog_candidates
    SET source_title_id = reverse_new,
        error = NULL,
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND source_title_id = reverse_old;

    UPDATE source_title_mappings
    SET source_title_id = helmut_new,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL,
        updated_at = now()
    WHERE title_id = 45665
      AND source_key = 'mwx-mangapoisk'
      AND source_title_id IN (helmut_old, helmut_new);
    GET DIAGNOSTICS changed = ROW_COUNT;
    IF changed = 0 THEN
        RAISE EXCEPTION 'MangaPoisk mapping for title 45665 was not found';
    END IF;

    UPDATE source_releases AS release
    SET source_chapter_id = helmut_new || substring(release.source_chapter_id FROM length(helmut_old) + 1),
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = 45665
      AND release.source_key = 'mwx-mangapoisk'
      AND release.source_chapter_id LIKE helmut_old || '/chapter/%';

    UPDATE mwx_catalog_candidates
    SET source_title_id = helmut_new,
        error = NULL,
        updated_at = now()
    WHERE source_key = 'mwx-mangapoisk'
      AND source_title_id = helmut_old;

    UPDATE source_releases AS release
    SET is_available = false,
        updated_at = now()
    FROM logical_chapters AS chapter
    WHERE release.logical_chapter_id = chapter.id
      AND chapter.title_id = 76413
      AND release.source_key = 'mwx-mangabuff'
      AND release.is_available;

    DELETE FROM source_title_mappings
    WHERE title_id = 76413
      AND source_key = 'mwx-mangabuff'
      AND source_title_id = buff_dead;

    UPDATE mwx_catalog_candidates
    SET state = 'failed',
        error = 'MangaBuff title page permanently returns HTTP 404',
        updated_at = now()
    WHERE source_key = 'mwx-mangabuff'
      AND source_title_id = buff_dead;

    RAISE NOTICE 'MangaPoisk titles 27899 and 45665 moved; missing MangaBuff title 76413 retired';
END $$;

COMMIT;
