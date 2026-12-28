\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
DECLARE
    affected_title constant integer := 61736;
    affected_source constant text := 'mwx-mangabuff';
    obsolete_url constant text := 'https://mangabuff.ru/manga/skazochnyi-kotik';
    reason constant text := 'MangaBuff title and sampled chapters return HTTP 404';
    stored_url text;
    stored_error text;
    hidden integer;
    removed integer;
BEGIN
    PERFORM id FROM titles WHERE id = affected_title FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Issue 584: title % does not exist', affected_title;
    END IF;

    SELECT m.source_title_id, m.chapter_refresh_error INTO stored_url, stored_error
    FROM source_title_mappings m
    WHERE m.title_id = affected_title AND m.source_key = affected_source
    FOR UPDATE;

    IF stored_url IS NOT NULL AND (
        stored_url <> obsolete_url OR strpos(coalesce(stored_error, ''), '404') = 0
    ) THEN
        RAISE EXCEPTION 'Issue 584: mapping or refresh failure has changed';
    END IF;
    IF EXISTS (
        SELECT 1 FROM source_title_mappings m
        WHERE m.source_key = affected_source AND m.source_title_id = obsolete_url
          AND m.title_id <> affected_title
    ) THEN
        RAISE EXCEPTION 'Issue 584: URL belongs to another title';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
        WHERE c.title_id = affected_title AND r.source_key <> affected_source AND r.is_available
    ) THEN
        RAISE EXCEPTION 'Issue 584: no available releases from other sources';
    END IF;
    IF stored_url IS NULL AND EXISTS (
        SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
        WHERE c.title_id = affected_title AND r.source_key = affected_source AND r.is_available
    ) THEN
        RAISE EXCEPTION 'Issue 584: available releases exist without the expected mapping';
    END IF;

    UPDATE source_releases r
    SET is_available = false, updated_at = now()
    FROM logical_chapters c
    WHERE c.id = r.logical_chapter_id AND c.title_id = affected_title
      AND r.source_key = affected_source AND r.is_available;
    GET DIAGNOSTICS hidden = ROW_COUNT;

    DELETE FROM source_title_mappings m
    WHERE m.title_id = affected_title AND m.source_key = affected_source
      AND m.source_title_id = obsolete_url;
    GET DIAGNOSTICS removed = ROW_COUNT;
    IF removed <> (CASE WHEN stored_url IS NULL THEN 0 ELSE 1 END) THEN
        RAISE EXCEPTION 'Issue 584: unexpected mapping removal count %', removed;
    END IF;

    UPDATE mwx_catalog_candidates c
    SET state = 'failed', error = reason, updated_at = now()
    WHERE c.source_key = affected_source AND c.source_title_id = obsolete_url
      AND (c.title_id IS NULL OR c.title_id = affected_title)
      AND (c.state, c.error) IS DISTINCT FROM ('failed', reason);

    IF EXISTS (
        SELECT 1 FROM source_title_mappings m
        WHERE m.title_id = affected_title AND m.source_key = affected_source
    ) OR EXISTS (
        SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
        WHERE c.title_id = affected_title AND r.source_key = affected_source AND r.is_available
    ) THEN
        RAISE EXCEPTION 'Issue 584: MangaBuff mapping or available releases remain';
    END IF;
    RAISE NOTICE 'Issue 584: removed % MangaBuff mapping(s), hid % release(s)', removed, hidden;
END $$;

SELECT count(*) AS retained_mangabuff_release_rows,
       count(*) FILTER (WHERE r.is_available) AS available_mangabuff_releases
FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
WHERE c.title_id = 61736 AND r.source_key = 'mwx-mangabuff';

COMMIT;
