\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE parser_issue_resumes (
    title_id integer NOT NULL,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    PRIMARY KEY (title_id, source_key)
) ON COMMIT DROP;

INSERT INTO parser_issue_resumes (title_id, source_key, source_title_id) VALUES
    (68148, 'mwx-mangakatana',
     'https://mangakatana.com/manga/eternally-regressing-knight.27300'),
    (1982, 'mwx-mangakatana',
     'https://mangakatana.com/manga/ranma-1-2.5058'),
    (24571, 'mwx-mangakatana',
     'https://mangakatana.com/manga/i-am-the-sorcerer-king.19765'),
    (83734, 'mwx-mangarawclub',
     'https://www.mgeko.cc/manga/c8nu-embarrassment-game/'),
    (131308, 'mwx-mangarawclub',
     'https://www.mgeko.cc/manga/qmor-the-sword-emperors-path-to-namgung/'),
    (79604, 'mwx-mangarawclub',
     'https://www.mgeko.cc/manga/assistant/'),
    (68148, 'mwx-mangarawclub',
     'https://www.mgeko.cc/manga/eternally-regressing-knight/');

DO $$
DECLARE
    missing text;
BEGIN
    SELECT string_agg(
        resume.title_id || '/' || resume.source_key,
        ', ' ORDER BY resume.title_id, resume.source_key
    )
    INTO missing
    FROM parser_issue_resumes AS resume
    LEFT JOIN source_title_mappings AS mapping
      ON mapping.title_id = resume.title_id
     AND mapping.source_key = resume.source_key
     AND mapping.source_title_id = resume.source_title_id
    WHERE mapping.id IS NULL;

    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'Expected source mappings were not found: %', missing;
    END IF;
END $$;

UPDATE source_title_mappings AS mapping
SET chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM parser_issue_resumes AS resume
WHERE mapping.title_id = resume.title_id
  AND mapping.source_key = resume.source_key
  AND mapping.source_title_id = resume.source_title_id;

SELECT mapping.title_id, mapping.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error
FROM source_title_mappings AS mapping
JOIN parser_issue_resumes AS resume
  ON mapping.title_id = resume.title_id
 AND mapping.source_key = resume.source_key
 AND mapping.source_title_id = resume.source_title_id
ORDER BY mapping.title_id, mapping.source_key;

COMMIT;
