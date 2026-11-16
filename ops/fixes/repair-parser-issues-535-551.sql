\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE parser_issue_resumes (
    title_id integer NOT NULL,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    PRIMARY KEY (title_id, source_key)
) ON COMMIT DROP;

INSERT INTO parser_issue_resumes (title_id, source_key, source_title_id) VALUES
    (38, 'mwx-remanga',
     'https://remanga.org/manga/<29.04.2026>one_piece_'),
    (41, 'mwx-remanga',
     'https://remanga.org/manga/baby-steps'),
    (12908, 'mwx-remanga',
     'https://remanga.org/manga/ao-ashi_'),
    (22939, 'mwx-remanga',
     'https://remanga.org/manga/its-sudden-but-i-came-to-another-world-but-i-hope-to-live-safely_'),
    (30370, 'mwx-remanga',
     'https://remanga.org/manga/record-of-the-war-god'),
    (44164, 'mwx-remanga',
     'https://remanga.org/manga/damn-reicarnation_'),
    (65014, 'mwx-remanga',
     'https://remanga.org/manga/survive-at-the-academy_'),
    (68148, 'mwx-remanga',
     'https://remanga.org/manga/articles-that-live-only-for-today'),
    (71046, 'mwx-remanga',
     'https://remanga.org/manga/absolute-reign'),
    (79548, 'mwx-remanga',
     'https://remanga.org/manga/<29.04.2026>became-a-supporter-of-villains'),
    (85603, 'mwx-remanga',
     'https://remanga.org/manga/rmunlimited-bacterimancer');

CREATE TEMP TABLE parser_issue_retirements (
    title_id integer NOT NULL,
    source_key text NOT NULL,
    source_title_id text NOT NULL,
    PRIMARY KEY (title_id, source_key)
) ON COMMIT DROP;

INSERT INTO parser_issue_retirements (title_id, source_key, source_title_id) VALUES
    (38, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/one_piece/'),
    (12908, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/ao_ashi/'),
    (12908, 'mwx-mangatown',
     'https://www.mangatown.com/manga/ao_ashi/'),
    (22939, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/isekai_demo_bunan_ni_ikitai_shoukougun/'),
    (22939, 'mwx-mangatown',
     'https://www.mangatown.com/manga/isekai_demo_bunan_ni_ikitai_shoukougun/'),
    (65014, 'mwx-mangahere',
     'https://www.mangahere.cc/manga/the_extra_s_academy_survival_guide/');

DO $$
DECLARE
    duplicate_target text;
BEGIN
    SELECT string_agg(
        target.title_id || '/' || target.source_key,
        ', ' ORDER BY target.title_id, target.source_key
    )
    INTO duplicate_target
    FROM (
        SELECT resume.title_id, resume.source_key
        FROM parser_issue_resumes AS resume
        JOIN source_title_mappings AS mapping
          ON mapping.title_id = resume.title_id
         AND mapping.source_key = resume.source_key
         AND mapping.source_title_id = resume.source_title_id
        GROUP BY resume.title_id, resume.source_key
        HAVING count(*) > 1

        UNION ALL

        SELECT retirement.title_id, retirement.source_key
        FROM parser_issue_retirements AS retirement
        JOIN source_title_mappings AS mapping
          ON mapping.title_id = retirement.title_id
         AND mapping.source_key = retirement.source_key
         AND mapping.source_title_id = retirement.source_title_id
        GROUP BY retirement.title_id, retirement.source_key
        HAVING count(*) > 1
    ) AS target;

    IF duplicate_target IS NOT NULL THEN
        RAISE EXCEPTION 'Duplicate targeted source mappings: %', duplicate_target;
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

UPDATE source_releases AS release
SET is_available = false,
    updated_at = now()
FROM logical_chapters AS chapter, parser_issue_retirements AS retirement
WHERE release.logical_chapter_id = chapter.id
  AND chapter.title_id = retirement.title_id
  AND release.source_key = retirement.source_key
  AND release.source_chapter_id LIKE retirement.source_title_id || '%'
  AND release.is_available;

DELETE FROM source_title_mappings AS mapping
USING parser_issue_retirements AS retirement
WHERE mapping.title_id = retirement.title_id
  AND mapping.source_key = retirement.source_key
  AND mapping.source_title_id = retirement.source_title_id;

UPDATE mwx_catalog_candidates AS candidate
SET state = 'failed',
    error = 'Source title page permanently returns HTTP 404',
    updated_at = now()
FROM parser_issue_retirements AS retirement
WHERE candidate.source_key = retirement.source_key
  AND candidate.source_title_id = retirement.source_title_id;

SELECT resume.title_id, resume.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error
FROM parser_issue_resumes AS resume
LEFT JOIN source_title_mappings AS mapping
  ON mapping.title_id = resume.title_id
 AND mapping.source_key = resume.source_key
 AND mapping.source_title_id = resume.source_title_id
ORDER BY resume.title_id;

SELECT retirement.title_id, retirement.source_key,
       count(mapping.id) AS remaining_mappings,
       count(release.id) FILTER (WHERE release.is_available) AS available_releases
FROM parser_issue_retirements AS retirement
LEFT JOIN source_title_mappings AS mapping
  ON mapping.title_id = retirement.title_id
 AND mapping.source_key = retirement.source_key
 AND mapping.source_title_id = retirement.source_title_id
LEFT JOIN logical_chapters AS chapter
  ON chapter.title_id = retirement.title_id
LEFT JOIN source_releases AS release
  ON release.logical_chapter_id = chapter.id
 AND release.source_key = retirement.source_key
 AND release.source_chapter_id LIKE retirement.source_title_id || '%'
GROUP BY retirement.title_id, retirement.source_key
ORDER BY retirement.title_id, retirement.source_key;

COMMIT;
