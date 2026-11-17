\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE stale_source_errors (
    title_id integer NOT NULL,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    expected_error text NOT NULL,
    PRIMARY KEY (title_id, source_key)
) ON COMMIT DROP;

INSERT INTO stale_source_errors (
    title_id, source_key, source_title_id, expected_error
) VALUES
    (
        68148,
        'mwx-mangabuff',
        'https://mangabuff.ru/manga/rycar-zhivushchii-odnim-dnem',
        'mangabuff: главы не найдены; возможно, источник требует адаптер'
    ),
    (
        68148,
        'mwx-mangakatana',
        'https://mangakatana.com/manga/eternally-regressing-knight.27300',
        'mangakatana: главы не найдены; возможно, источник требует адаптер'
    );

DO $$
DECLARE
    missing_targets text;
    unexpected_targets text;
BEGIN
    SELECT string_agg(
        target.title_id || '/' || target.source_key,
        ', ' ORDER BY target.title_id, target.source_key
    )
    INTO missing_targets
    FROM stale_source_errors AS target
    LEFT JOIN source_title_mappings AS mapping
      ON mapping.title_id = target.title_id
     AND mapping.source_key = target.source_key
     AND mapping.source_title_id = target.source_title_id
    WHERE mapping.id IS NULL;

    IF missing_targets IS NOT NULL THEN
        RAISE EXCEPTION 'Missing targeted source mappings: %', missing_targets;
    END IF;

    SELECT string_agg(
        target.title_id || '/' || target.source_key,
        ', ' ORDER BY target.title_id, target.source_key
    )
    INTO unexpected_targets
    FROM stale_source_errors AS target
    JOIN source_title_mappings AS mapping
      ON mapping.title_id = target.title_id
     AND mapping.source_key = target.source_key
     AND mapping.source_title_id = target.source_title_id
    WHERE mapping.chapter_refresh_error IS NOT NULL
      AND mapping.chapter_refresh_error <> target.expected_error;

    IF unexpected_targets IS NOT NULL THEN
        RAISE EXCEPTION 'Targeted mappings have unexpected errors: %', unexpected_targets;
    END IF;
END $$;

UPDATE source_title_mappings AS mapping
SET chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM stale_source_errors AS target
WHERE mapping.title_id = target.title_id
  AND mapping.source_key = target.source_key
  AND mapping.source_title_id = target.source_title_id
  AND mapping.chapter_refresh_error = target.expected_error;

DO $$
DECLARE
    invalid_targets text;
BEGIN
    SELECT string_agg(
        target.title_id || '/' || target.source_key,
        ', ' ORDER BY target.title_id, target.source_key
    )
    INTO invalid_targets
    FROM stale_source_errors AS target
    JOIN source_title_mappings AS mapping
      ON mapping.title_id = target.title_id
     AND mapping.source_key = target.source_key
     AND mapping.source_title_id = target.source_title_id
    WHERE mapping.chapter_refresh_error IS NOT NULL
       OR mapping.chapter_refresh_failed_at IS NOT NULL
       OR mapping.chapters_refreshed_at IS NOT NULL;

    IF invalid_targets IS NOT NULL THEN
        RAISE EXCEPTION 'Targeted mappings were not requeued: %', invalid_targets;
    END IF;
END $$;

SELECT mapping.title_id, mapping.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error, mapping.chapter_refresh_failed_at,
       mapping.chapters_refreshed_at
FROM stale_source_errors AS target
JOIN source_title_mappings AS mapping
  ON mapping.title_id = target.title_id
 AND mapping.source_key = target.source_key
 AND mapping.source_title_id = target.source_title_id
ORDER BY mapping.source_key;

COMMIT;
