\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TEMP TABLE vigilante_retired_mappings (
    issue_number integer PRIMARY KEY,
    source_key text NOT NULL UNIQUE,
    source_title_id text NOT NULL
) ON COMMIT DROP;

INSERT INTO vigilante_retired_mappings VALUES
    (578, 'mwx-mangahere', 'https://www.mangahere.cc/manga/vigilante_boku_no_hero_academia_illegals/'),
    (579, 'mwx-mangatown', 'https://www.mangatown.com/manga/vigilante_boku_no_hero_academia_illegals/');

DO $$
DECLARE
    affected_title constant integer := 14778;
    reason constant text := 'Vigilante title URL returns HTTP 404; no working replacement confirmed';
    target vigilante_retired_mappings%ROWTYPE;
    mappings text[];
    removed integer;
BEGIN
    PERFORM id FROM titles WHERE id = affected_title FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Expected title % to exist', affected_title;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
        WHERE c.title_id = affected_title AND r.is_available
          AND r.source_key NOT IN (SELECT source_key FROM vigilante_retired_mappings)
    ) THEN
        RAISE EXCEPTION 'Title % has no available releases from other sources', affected_title;
    END IF;

    FOR target IN SELECT * FROM vigilante_retired_mappings ORDER BY issue_number LOOP
        SELECT ARRAY(
            SELECT m.source_title_id FROM source_title_mappings m
            WHERE m.title_id = affected_title AND m.source_key = target.source_key
            FOR UPDATE
        ) INTO mappings;

        IF mappings NOT IN (ARRAY[]::text[], ARRAY[target.source_title_id]) THEN
            RAISE EXCEPTION 'Issue %: unexpected mapping %', target.issue_number, mappings;
        END IF;
        IF EXISTS (
            SELECT 1 FROM source_title_mappings m
            WHERE m.source_key = target.source_key AND m.source_title_id = target.source_title_id
              AND m.title_id <> affected_title
        ) THEN
            RAISE EXCEPTION 'Issue %: URL belongs to another title', target.issue_number;
        END IF;
        IF EXISTS (
            SELECT 1 FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
            WHERE c.title_id = affected_title AND r.source_key = target.source_key AND r.is_available
        ) THEN
            RAISE EXCEPTION 'Issue %: unexpected available releases', target.issue_number;
        END IF;

        DELETE FROM source_title_mappings m
        WHERE m.title_id = affected_title AND m.source_key = target.source_key
          AND m.source_title_id = target.source_title_id;
        GET DIAGNOSTICS removed = ROW_COUNT;
        IF removed <> cardinality(mappings) THEN
            RAISE EXCEPTION 'Issue %: unexpected removal count %', target.issue_number, removed;
        END IF;

        UPDATE mwx_catalog_candidates c
        SET state = 'failed', error = reason, updated_at = now()
        WHERE c.source_key = target.source_key AND c.source_title_id = target.source_title_id
          AND (c.title_id IS NULL OR c.title_id = affected_title)
          AND (c.state, c.error) IS DISTINCT FROM ('failed', reason);

        RAISE NOTICE 'Issue %: removed % mapping(s)', target.issue_number, removed;
    END LOOP;
END $$;

SELECT t.issue_number, t.source_key, count(m.id) AS remaining_mappings
FROM vigilante_retired_mappings t
LEFT JOIN source_title_mappings m ON m.title_id = 14778 AND m.source_key = t.source_key
GROUP BY t.issue_number, t.source_key
ORDER BY t.issue_number;

SELECT r.source_key, count(*) AS available_releases
FROM logical_chapters c JOIN source_releases r ON r.logical_chapter_id = c.id
WHERE c.title_id = 14778 AND r.is_available
GROUP BY r.source_key ORDER BY r.source_key;

COMMIT;
