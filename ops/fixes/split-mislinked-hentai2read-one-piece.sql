\set ON_ERROR_STOP on

BEGIN;

DO $$
DECLARE
    source_url constant text := 'https://hentai2read.com/one_piece_nami_saga_choppers_awakening/';
    source_key_value constant text := 'mwx-hentai2read';
    mapping_row source_title_mappings%ROWTYPE;
    snapshot jsonb;
    source_name text;
    language_code text;
    new_title_id integer;
    release_row record;
    new_chapter_id integer;
BEGIN
    SELECT * INTO mapping_row
    FROM source_title_mappings
    WHERE source_key = source_key_value AND source_title_id = source_url
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE NOTICE 'Hentai2Read mapping is absent; nothing to repair';
        RETURN;
    END IF;

    snapshot := mapping_row.metadata_snapshot::jsonb;
    source_name := snapshot->>'title';
    language_code := coalesce(snapshot->>'language', 'en');

    IF source_name IS NULL OR source_name = '' THEN
        RAISE EXCEPTION 'Mapping % has no title in metadata_snapshot', mapping_row.id;
    END IF;

    SELECT id INTO new_title_id
    FROM titles
    WHERE mangadex_id = 'local:hentai2read:one-piece-nami-saga-choppers-awakening';

    IF new_title_id IS NULL THEN
        INSERT INTO titles (
            mangadex_id, title, localized_titles, alt_titles, description,
            cover_image, status, is_adult, available_chapter_languages
        ) VALUES (
            'local:hentai2read:one-piece-nami-saga-choppers-awakening',
            source_name,
            jsonb_build_object(language_code, source_name)::json,
            jsonb_build_array(source_name)::json,
            snapshot->>'description',
            snapshot->>'cover_image',
            snapshot->>'status',
            true,
            jsonb_build_array(language_code)::json
        ) RETURNING id INTO new_title_id;

        UPDATE titles
        SET cover_image = '/api/mwx/covers/' || new_title_id
        WHERE id = new_title_id;
    END IF;

    snapshot := jsonb_set(snapshot, '{alt_titles}', jsonb_build_array(source_name));
    UPDATE source_title_mappings
    SET title_id = new_title_id,
        metadata_snapshot = snapshot::json,
        chapter_refresh_error = NULL,
        chapter_refresh_failed_at = NULL,
        chapters_refreshed_at = NULL
    WHERE id = mapping_row.id;

    UPDATE mwx_catalog_candidates
    SET title_id = new_title_id,
        metadata_snapshot = snapshot::json,
        updated_at = now()
    WHERE source_key = source_key_value AND source_title_id = source_url;

    FOR release_row IN
        SELECT r.id AS release_id, l.chapter_number, l.volume_number
        FROM source_releases r
        JOIN logical_chapters l ON l.id = r.logical_chapter_id
        WHERE l.title_id = mapping_row.title_id AND r.source_key = source_key_value
    LOOP
        INSERT INTO logical_chapters (title_id, chapter_number, volume_number)
        VALUES (new_title_id, release_row.chapter_number, release_row.volume_number)
        ON CONFLICT (title_id, chapter_number) DO UPDATE
        SET volume_number = CASE
            WHEN logical_chapters.volume_number = '' THEN excluded.volume_number
            ELSE logical_chapters.volume_number
        END
        RETURNING id INTO new_chapter_id;

        UPDATE source_releases
        SET logical_chapter_id = new_chapter_id
        WHERE id = release_row.release_id;
    END LOOP;

    RAISE NOTICE 'Moved mapping % from title % to title %',
        mapping_row.id, mapping_row.title_id, new_title_id;
END $$;

COMMIT;
