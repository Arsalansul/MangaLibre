\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    item record;
    changed integer;
BEGIN
    FOR item IN
        SELECT * FROM (VALUES
            (
                32625,
                'https://mangapoisk.me/manga/shadow-of-the-empress',
                'https://mangapoisk.me/manga/shadow-of-the-empress-abs3s4W'
            ),
            (
                49999,
                'https://mangapoisk.me/manga/all-attribute-martial-arts',
                'https://mangapoisk.me/manga/all-attribute-martial-arts-abs3794'
            )
        ) AS links(title_id, old_url, new_url)
    LOOP
        DELETE FROM mwx_catalog_candidates AS candidate
        WHERE candidate.source_key = 'mwx-mangapoisk'
          AND candidate.source_title_id = item.new_url
          AND EXISTS (
              SELECT 1
              FROM mwx_catalog_candidates AS old_candidate
              WHERE old_candidate.source_key = 'mwx-mangapoisk'
                AND old_candidate.source_title_id = item.old_url
          );

        UPDATE source_title_mappings
        SET source_title_id = item.new_url,
            chapter_refresh_error = NULL,
            chapter_refresh_failed_at = NULL,
            chapters_refreshed_at = NULL,
            updated_at = now()
        WHERE source_title_mappings.title_id = item.title_id
          AND source_key = 'mwx-mangapoisk'
          AND source_title_id IN (item.old_url, item.new_url);
        GET DIAGNOSTICS changed = ROW_COUNT;

        IF changed = 0 THEN
            RAISE EXCEPTION 'MangaPoisk mapping for title % was not found', item.title_id;
        END IF;

        UPDATE source_releases AS release
        SET source_chapter_id = item.new_url
                || substring(release.source_chapter_id FROM length(item.old_url) + 1),
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = item.title_id
          AND release.source_key = 'mwx-mangapoisk'
          AND release.source_chapter_id LIKE item.old_url || '/chapter/%';

        UPDATE mwx_catalog_candidates
        SET source_title_id = item.new_url,
            error = NULL,
            updated_at = now()
        WHERE source_key = 'mwx-mangapoisk'
          AND source_title_id = item.old_url;

        UPDATE titles
        SET rating_seed_source_url = item.new_url
        WHERE id = item.title_id
          AND rating_seed_source = 'MangaPoisk'
          AND rating_seed_source_url = item.old_url;

        RAISE NOTICE 'MangaPoisk title % now uses %', item.title_id, item.new_url;
    END LOOP;

    UPDATE source_title_mappings
    SET chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL,
        updated_at = now()
    WHERE (title_id, source_key) IN (
        (120517, 'mwx-hentai2read'),
        (129584, 'mwx-hentai2read'),
        (153162, 'mwx-hentai2read'),
        (8108, 'mwx-unicomics')
    );

    RAISE NOTICE 'Hentai2Read titles 120517, 129584, 153162 and UniComics title 8108 queued for refresh';
END $$;

COMMIT;
