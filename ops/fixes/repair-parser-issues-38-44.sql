\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    repair record;
    changed integer;
BEGIN
    FOR repair IN
        SELECT * FROM (VALUES
            (33615, 'mwx-mangapoisk',
             'https://mangapoisk.me/manga/to-save-yang-ha-ri-abs3cCK',
             'https://mangapoisk.me/manga/to-save-yang-ha-ri-abs3kn1'),
            (65018, 'mwx-mangapoisk',
             'https://mangapoisk.me/manga/exclusive-maid-of-the-evil-empress-abs3MZA',
             'https://mangapoisk.me/manga/exclusive-maid-of-the-evil-empress-abs3vXT'),
            (35324, 'mwx-mangapoisk',
             'https://mangapoisk.me/manga/happy-ending-for-the-time-limited-villainess-abs3eLu',
             'https://mangapoisk.me/manga/happy-ending-for-the-time-limited-villainess-abs3z0x'),
            (25778, 'mwx-mangapoisk',
             'https://mangapoisk.me/manga/flowers-in-the-secret-place-abs3yCD',
             'https://mangapoisk.me/manga/flowers-in-the-secret-place-abs35HG'),
            (16051, 'mwx-remanga',
             'https://remanga.org/manga/i-want-to-be-normal',
             'https://remanga.org/manga/i-want-to-be-normal----')
        ) AS repairs(title_id, source_key, old_url, new_url)
    LOOP
        DELETE FROM mwx_catalog_candidates AS candidate
        WHERE candidate.source_key = repair.source_key
          AND candidate.source_title_id = repair.new_url
          AND EXISTS (
              SELECT 1
              FROM mwx_catalog_candidates AS old_candidate
              WHERE old_candidate.source_key = repair.source_key
                AND old_candidate.source_title_id = repair.old_url
          );

        UPDATE source_title_mappings
        SET source_title_id = repair.new_url,
            chapter_refresh_error = NULL,
            chapter_refresh_failed_at = NULL,
            chapters_refreshed_at = NULL,
            updated_at = now()
        WHERE title_id = repair.title_id
          AND source_key = repair.source_key
          AND source_title_id IN (repair.old_url, repair.new_url);
        GET DIAGNOSTICS changed = ROW_COUNT;

        IF changed <> 1 THEN
            RAISE EXCEPTION 'Expected one % mapping for title %, changed %',
                repair.source_key, repair.title_id, changed;
        END IF;

        UPDATE source_releases AS release
        SET source_chapter_id = repair.new_url
                || substring(release.source_chapter_id FROM length(repair.old_url) + 1),
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = repair.title_id
          AND release.source_key = repair.source_key
          AND release.source_chapter_id LIKE repair.old_url || '/%';

        UPDATE mwx_catalog_candidates
        SET source_title_id = repair.new_url,
            state = 'imported',
            error = NULL,
            updated_at = now()
        WHERE source_key = repair.source_key
          AND source_title_id = repair.old_url;

        UPDATE titles
        SET rating_seed_source_url = repair.new_url
        WHERE id = repair.title_id
          AND rating_seed_source_url = repair.old_url;
    END LOOP;
END $$;

DO $$
DECLARE
    title_id_value constant integer := 131237;
    source_key_value constant text := 'mwx-hentai2read';
    dead_url constant text := 'https://hentai2read.com/the+wild_sex_i_had_with_my_nephews/';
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

    IF removed_mappings <> 1 THEN
        RAISE EXCEPTION 'Expected one Hentai2Read mapping for title %, removed %',
            title_id_value, removed_mappings;
    END IF;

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
      AND rating_seed_source_url = dead_url;

    RAISE NOTICE 'Hentai2Read title % retired: % mapping(s) removed, % release(s) hidden',
        title_id_value, removed_mappings, hidden_releases;
END $$;

UPDATE source_title_mappings
SET chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
WHERE title_id = 96934
  AND source_key = 'mwx-unicomics'
  AND source_title_id = 'https://unicomics.ru/comics/series/world-of-warcraft-ashbringer';

COMMIT;
