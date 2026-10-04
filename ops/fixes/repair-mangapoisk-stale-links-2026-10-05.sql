\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE mangapoisk_link_fixes (
    title_id integer PRIMARY KEY,
    old_url text NOT NULL UNIQUE,
    new_url text NOT NULL UNIQUE
) ON COMMIT DROP;

INSERT INTO mangapoisk_link_fixes (title_id, old_url, new_url) VALUES
    (38446,
     'https://mangapoisk.me/manga/the-dark-magician-transmigrates-after-66666-years-abs3zdy',
     'https://mangapoisk.me/manga/the-dark-magician-transmigrates-after-66666-years-abs38Yj'),
    (39808,
     'https://mangapoisk.me/manga/how-to-survive-as-a-maid-in-a-horror-game-abs3B6Q',
     'https://mangapoisk.me/manga/how-to-survive-as-a-maid-in-a-horror-game-abs3t1i'),
    (39983,
     'https://mangapoisk.me/manga/the-legendary-spearman-returns-abs3D0L',
     'https://mangapoisk.me/manga/the-legendary-spearman-returns-abs3dEp'),
    (65125,
     'https://mangapoisk.me/manga/sss-rank-paladin-who-transcends-common-sense',
     'https://mangapoisk.me/manga/sss-rank-paladin-who-transcends-common-sense-abs3hef'),
    (69815,
     'https://mangapoisk.me/manga/the-best-childhood-friend-in-the-world-abs3p9t',
     'https://mangapoisk.me/manga/the-best-childhood-friend-in-the-world-abs3SgI'),
    (70087,
     'https://mangapoisk.me/manga/the-artistic-genius-of-music-is-the-reincarnation-of-paganini-abs3q63',
     'https://mangapoisk.me/manga/the-artistic-genius-of-music-is-the-reincarnation-of-paganini-abs3o14'),
    (86288,
     'https://mangapoisk.me/manga/i-m-a-fan-of-the-prince-abs3Cji',
     'https://mangapoisk.me/manga/i-m-a-fan-of-the-prince-abs3dmJ');

DO $$
DECLARE
    missing text;
BEGIN
    SELECT string_agg(f.title_id::text, ', ' ORDER BY f.title_id)
    INTO missing
    FROM mangapoisk_link_fixes AS f
    LEFT JOIN source_title_mappings AS mapping
      ON mapping.title_id = f.title_id
     AND mapping.source_key = 'mwx-mangapoisk'
     AND mapping.source_title_id IN (f.old_url, f.new_url)
    WHERE mapping.id IS NULL;

    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'MangaPoisk mappings were not found for title ids: %', missing;
    END IF;
END $$;

DELETE FROM mwx_catalog_candidates AS candidate
USING mangapoisk_link_fixes AS fix
WHERE candidate.source_key = 'mwx-mangapoisk'
  AND candidate.source_title_id = fix.new_url
  AND EXISTS (
      SELECT 1
      FROM mwx_catalog_candidates AS old_candidate
      WHERE old_candidate.source_key = 'mwx-mangapoisk'
        AND old_candidate.source_title_id = fix.old_url
  );

UPDATE source_releases AS release
SET source_chapter_id = fix.new_url
        || substring(release.source_chapter_id FROM length(fix.old_url) + 1),
    updated_at = now()
FROM logical_chapters AS chapter, mangapoisk_link_fixes AS fix
WHERE release.logical_chapter_id = chapter.id
  AND chapter.title_id = fix.title_id
  AND release.source_key = 'mwx-mangapoisk'
  AND release.source_chapter_id LIKE fix.old_url || '/chapter/%';

UPDATE source_title_mappings AS mapping
SET source_title_id = fix.new_url,
    chapter_refresh_error = NULL,
    chapter_refresh_failed_at = NULL,
    chapters_refreshed_at = NULL,
    updated_at = now()
FROM mangapoisk_link_fixes AS fix
WHERE mapping.title_id = fix.title_id
  AND mapping.source_key = 'mwx-mangapoisk'
  AND mapping.source_title_id IN (fix.old_url, fix.new_url);

UPDATE mwx_catalog_candidates AS candidate
SET source_title_id = fix.new_url,
    error = NULL,
    updated_at = now()
FROM mangapoisk_link_fixes AS fix
WHERE candidate.source_key = 'mwx-mangapoisk'
  AND candidate.source_title_id = fix.old_url;

UPDATE titles AS title
SET rating_seed_source_url = fix.new_url
FROM mangapoisk_link_fixes AS fix
WHERE title.id = fix.title_id
  AND title.rating_seed_source = 'MangaPoisk'
  AND title.rating_seed_source_url = fix.old_url;

SELECT mapping.title_id, mapping.source_title_id
FROM source_title_mappings AS mapping
JOIN mangapoisk_link_fixes AS fix ON fix.title_id = mapping.title_id
WHERE mapping.source_key = 'mwx-mangapoisk'
ORDER BY mapping.title_id;

COMMIT;
