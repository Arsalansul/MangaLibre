\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
DECLARE
    affected_title constant integer := 37539;
    affected_source constant text := 'mwx-mangatown';
    obsolete_url constant text := 'https://www.mangatown.com/manga/black_clover_sd_asta_s_road_to_the_wizard_king/';
    mappings text[];
    removed integer;
BEGIN
    PERFORM id FROM titles WHERE id = affected_title FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Issue 571: title % does not exist', affected_title;
    END IF;

    SELECT ARRAY(
        SELECT source_title_id FROM source_title_mappings
        WHERE title_id = affected_title AND source_key = affected_source
        FOR UPDATE
    ) INTO mappings;
    IF mappings NOT IN (ARRAY[]::text[], ARRAY[obsolete_url]) THEN
        RAISE EXCEPTION 'Issue 571: unexpected MangaTown mappings %', mappings;
    END IF;
    IF EXISTS (
        SELECT 1 FROM source_title_mappings
        WHERE source_key = affected_source AND source_title_id = obsolete_url
          AND title_id <> affected_title
    ) THEN
        RAISE EXCEPTION 'Issue 571: obsolete URL belongs to another title';
    END IF;

    IF EXISTS (
        SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
        WHERE c.title_id = affected_title AND r.source_key = affected_source AND r.is_available
    ) THEN
        RAISE EXCEPTION 'Issue 571: unexpected available MangaTown releases';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
        WHERE c.title_id = affected_title AND r.source_key <> affected_source AND r.is_available
    ) THEN
        RAISE EXCEPTION 'Issue 571: no available alternative releases';
    END IF;

    DELETE FROM source_title_mappings
    WHERE title_id = affected_title AND source_key = affected_source AND source_title_id = obsolete_url;
    GET DIAGNOSTICS removed = ROW_COUNT;
    IF removed <> cardinality(mappings) THEN
        RAISE EXCEPTION 'Issue 571: unexpected deletion count %', removed;
    END IF;

    UPDATE mwx_catalog_candidates
    SET state = 'failed', error = 'MangaTown title URL returns HTTP 404', updated_at = now()
    WHERE source_key = affected_source AND source_title_id = obsolete_url
      AND (title_id IS NULL OR title_id = affected_title)
      AND (state, error) IS DISTINCT FROM ('failed', 'MangaTown title URL returns HTTP 404');

    RAISE NOTICE 'Issue 571: removed % MangaTown mapping(s) for title %', removed, affected_title;
END $$;

SELECT count(*) AS remaining_mangatown_mappings FROM source_title_mappings
WHERE title_id = 37539 AND source_key = 'mwx-mangatown';

SELECT r.source_key, count(*) AS available_releases
FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
WHERE c.title_id = 37539 AND r.is_available
GROUP BY r.source_key ORDER BY r.source_key;

COMMIT;
