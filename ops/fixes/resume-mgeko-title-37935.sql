\set ON_ERROR_STOP on

BEGIN;

UPDATE source_title_mappings
SET chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
WHERE title_id = 37935
  AND source_key = 'mwx-mangarawclub'
  AND source_title_id = 'https://www.mgeko.cc/manga/the-princess-is-evil/';

SELECT title_id, source_key, source_title_id, chapter_refresh_error
FROM source_title_mappings
WHERE title_id = 37935
  AND source_key = 'mwx-mangarawclub';

COMMIT;
