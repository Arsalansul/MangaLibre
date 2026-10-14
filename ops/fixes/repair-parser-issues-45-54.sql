\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE parser_issue_link_fixes (
    title_id integer PRIMARY KEY,
    source_key text NOT NULL,
    old_url text NOT NULL,
    new_url text NOT NULL,
    UNIQUE (source_key, old_url),
    UNIQUE (source_key, new_url)
) ON COMMIT DROP;

INSERT INTO parser_issue_link_fixes (title_id, source_key, old_url, new_url) VALUES
    (78345, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/disaster-strikes-i-evolve-into-the-crimson-king',
     'https://mangapoisk.me/manga/disaster-strikes-i-evolve-into-the-crimson-king-abs3XWQ'),
    (49237, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/the-part-time-nation-of-the-gods',
     'https://mangapoisk.me/manga/the-part-time-nation-of-the-gods-abs3VpN'),
    (86364, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-am-trying-to-divorce-my-villainous-husband-but-we-have-a-child-abs3WN6',
     'https://mangapoisk.me/manga/i-am-trying-to-divorce-my-villainous-husband-but-we-have-a-child-abs3VOg'),
    (86361, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/the-tyrant-of-alien-prison-my-shadow-can-evolve-infinitely',
     'https://mangapoisk.me/manga/the-tyrant-of-alien-prison-my-shadow-can-evolve-infinitely-abs3Ey7'),
    (26910, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/i-was-born-a-demon-king-daughter-abs3t6w',
     'https://mangapoisk.me/manga/i-was-born-a-demon-king-daughter-abs3cjo'),
    (15080, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/they-say-i-was-born-a-king-s-daughter-1-abs3Eqx',
     'https://mangapoisk.me/manga/they-say-i-was-born-a-king-s-daughter-1-abs3Ild'),
    (28211, 'mwx-mangapoisk',
     'https://mangapoisk.me/manga/beware-of-the-brothers-abs32pj',
     'https://mangapoisk.me/manga/beware-of-the-brothers-abs38OK');

DO $$
DECLARE
    missing text;
    duplicates text;
BEGIN
    SELECT string_agg(fix.title_id::text, ', ' ORDER BY fix.title_id)
    INTO missing
    FROM parser_issue_link_fixes AS fix
    LEFT JOIN source_title_mappings AS mapping
      ON mapping.title_id = fix.title_id
     AND mapping.source_key = fix.source_key
     AND mapping.source_title_id IN (fix.old_url, fix.new_url)
    WHERE mapping.id IS NULL;

    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'Expected source mappings were not found for title ids: %', missing;
    END IF;

    SELECT string_agg(grouped.title_id::text, ', ' ORDER BY grouped.title_id)
    INTO duplicates
    FROM (
        SELECT fix.title_id
        FROM parser_issue_link_fixes AS fix
        JOIN source_title_mappings AS mapping
          ON mapping.title_id = fix.title_id
         AND mapping.source_key = fix.source_key
         AND mapping.source_title_id IN (fix.old_url, fix.new_url)
        GROUP BY fix.title_id
        HAVING count(*) <> 1
    ) AS grouped;

    IF duplicates IS NOT NULL THEN
        RAISE EXCEPTION 'Expected exactly one source mapping for title ids: %', duplicates;
    END IF;
END $$;

DELETE FROM mwx_catalog_candidates AS candidate
USING parser_issue_link_fixes AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.new_url
  AND EXISTS (
      SELECT 1
      FROM mwx_catalog_candidates AS old_candidate
      WHERE old_candidate.source_key = fix.source_key
        AND old_candidate.source_title_id = fix.old_url
  );

UPDATE source_releases AS release
SET source_chapter_id = fix.new_url
        || substring(release.source_chapter_id FROM length(fix.old_url) + 1),
    updated_at = now()
FROM logical_chapters AS chapter, parser_issue_link_fixes AS fix
WHERE release.logical_chapter_id = chapter.id
  AND chapter.title_id = fix.title_id
  AND release.source_key = fix.source_key
  AND release.source_chapter_id LIKE fix.old_url || '/%';

UPDATE source_title_mappings AS mapping
SET source_title_id = fix.new_url,
    chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM parser_issue_link_fixes AS fix
WHERE mapping.title_id = fix.title_id
  AND mapping.source_key = fix.source_key
  AND mapping.source_title_id IN (fix.old_url, fix.new_url);

UPDATE mwx_catalog_candidates AS candidate
SET source_title_id = fix.new_url,
    state = 'imported',
    error = NULL,
    updated_at = now()
FROM parser_issue_link_fixes AS fix
WHERE candidate.source_key = fix.source_key
  AND candidate.source_title_id = fix.old_url;

UPDATE titles AS title
SET rating_seed_source_url = fix.new_url
FROM parser_issue_link_fixes AS fix
WHERE title.id = fix.title_id
  AND title.rating_seed_source_url = fix.old_url;

CREATE TEMP TABLE parser_issue_retirements (
    title_id integer PRIMARY KEY,
    source_key text NOT NULL,
    dead_url text NOT NULL,
    UNIQUE (source_key, dead_url)
) ON COMMIT DROP;

INSERT INTO parser_issue_retirements (title_id, source_key, dead_url) VALUES
    (151872, 'mwx-hentai2read',
     'https://hentai2read.com/mom_youre_no_longer_just_my_special_woman/'),
    (130242, 'mwx-hentai2read',
     'https://hentai2read.com/tsurunochan_mankan+zenseki/'),
    (80153, 'mwx-remanga',
     'https://remanga.org/manga/rmi-was-persecuted-as-a-commoners-child-without-infinite-magician-magicin-fact-it-has-infinite-magical-power');

DO $$
DECLARE
    retirement record;
    hidden_releases integer;
    removed_mappings integer;
BEGIN
    FOR retirement IN SELECT * FROM parser_issue_retirements ORDER BY title_id
    LOOP
        UPDATE source_releases AS release
        SET is_available = false,
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = retirement.title_id
          AND release.source_key = retirement.source_key
          AND release.is_available;
        GET DIAGNOSTICS hidden_releases = ROW_COUNT;

        DELETE FROM source_title_mappings
        WHERE title_id = retirement.title_id
          AND source_key = retirement.source_key
          AND source_title_id = retirement.dead_url;
        GET DIAGNOSTICS removed_mappings = ROW_COUNT;

        IF removed_mappings <> 1 THEN
            RAISE EXCEPTION 'Expected one % mapping for title %, removed %',
                retirement.source_key, retirement.title_id, removed_mappings;
        END IF;

        UPDATE mwx_catalog_candidates
        SET state = 'failed',
            error = 'Source title page permanently returns HTTP 404/410',
            updated_at = now()
        WHERE source_key = retirement.source_key
          AND source_title_id = retirement.dead_url;

        UPDATE titles
        SET rating_seed = NULL,
            rating_seed_count = 0,
            rating_seed_source = NULL,
            rating_seed_source_url = NULL,
            rating_seed_checked_at = NULL
        WHERE id = retirement.title_id
          AND rating_seed_source_url = retirement.dead_url;

        RAISE NOTICE 'Retired % title %: % mapping(s) removed, % release(s) hidden',
            retirement.source_key, retirement.title_id,
            removed_mappings, hidden_releases;
    END LOOP;
END $$;

SELECT mapping.title_id, mapping.source_key, mapping.source_title_id,
       mapping.chapter_refresh_error
FROM source_title_mappings AS mapping
WHERE (mapping.title_id, mapping.source_key) IN (
    SELECT title_id, source_key FROM parser_issue_link_fixes
)
ORDER BY mapping.title_id;

COMMIT;
