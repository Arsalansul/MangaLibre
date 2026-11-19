\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE parser_issue_link_fixes (
    issue_number integer PRIMARY KEY,
    title_id integer NOT NULL,
    source_key text NOT NULL,
    old_url text NOT NULL,
    new_url text NOT NULL,
    old_release_prefix text NOT NULL,
    new_release_prefix text NOT NULL,
    UNIQUE (title_id, source_key),
    UNIQUE (source_key, old_url),
    UNIQUE (source_key, new_url)
) ON COMMIT DROP;

INSERT INTO parser_issue_link_fixes (
    issue_number, title_id, source_key, old_url, new_url,
    old_release_prefix, new_release_prefix
) VALUES
    (
        558,
        38,
        'mwx-remanga',
        'https://remanga.org/manga/<29.04.2026>one_piece_',
        'https://remanga.org/manga/<13.10.2026>one_piece_',
        'https://remanga.org/manga/<29.04.2026>one_piece_',
        'https://remanga.org/manga/<13.10.2026>one_piece_'
    ),
    (
        559,
        26939,
        'mwx-mangahere',
        'https://www.mangahere.cc/manga/the_remarried_empress/',
        'https://www.mangahere.cc/manga/delete_the_remarried_empress/',
        'https://m.mangahere.cc/manga/the_remarried_empress/',
        'https://m.mangahere.cc/manga/delete_the_remarried_empress/'
    );

-- Issue #559: the catalogue importer already created an empty local title for
-- MangaHere's replacement URL. Keep the established MangaDex title, remove
-- only that strictly empty duplicate, and let the link migration below attach
-- the replacement identity to the canonical row.
CREATE TEMP TABLE parser_issue_duplicate_merge (
    issue_number integer PRIMARY KEY,
    keep_id integer NOT NULL,
    drop_id integer UNIQUE NOT NULL,
    source_key text NOT NULL,
    new_url text NOT NULL,
    canonical_mangadex_id text NOT NULL,
    UNIQUE (source_key, new_url)
) ON COMMIT DROP;

INSERT INTO parser_issue_duplicate_merge (
    issue_number, keep_id, drop_id, source_key, new_url,
    canonical_mangadex_id
) VALUES (
    559,
    26939,
    113963,
    'mwx-mangahere',
    'https://www.mangahere.cc/manga/delete_the_remarried_empress/',
    'ac6819d8-de35-442c-82dd-3444983d4f26'
);

DO $$
DECLARE
    merge_row parser_issue_duplicate_merge%ROWTYPE;
    unsafe_dependencies integer;
    keep_mappings integer;
    drop_mappings integer;
    total_drop_mappings integer;
    unexpected_candidates integer;
    removed integer;
BEGIN
    SELECT * INTO STRICT merge_row FROM parser_issue_duplicate_merge;

    IF NOT EXISTS (
        SELECT 1
        FROM titles
        WHERE id = merge_row.keep_id
          AND mangadex_id = merge_row.canonical_mangadex_id
    ) THEN
        RAISE EXCEPTION
            'Issue %: expected canonical title % was not found',
            merge_row.issue_number,
            merge_row.keep_id;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM titles
        WHERE id = merge_row.drop_id
          AND mangadex_id LIKE 'local:%'
    ) THEN
        RAISE EXCEPTION
            'Issue %: expected local duplicate title % was not found',
            merge_row.issue_number,
            merge_row.drop_id;
    END IF;

    SELECT
        (SELECT count(*) FROM logical_chapters WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM chapters WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM comments WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_favorites WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_ratings WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_library WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM reviews WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM title_relations WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM collection_items WHERE title_id = merge_row.drop_id)
      + (SELECT count(*) FROM user_recommendation_feedback
         WHERE title_id = merge_row.drop_id)
    INTO unsafe_dependencies;

    IF unsafe_dependencies <> 0 THEN
        RAISE EXCEPTION
            'Issue %: duplicate title % has % non-movable dependencies',
            merge_row.issue_number,
            merge_row.drop_id,
            unsafe_dependencies;
    END IF;

    SELECT count(*) INTO keep_mappings
    FROM source_title_mappings
    WHERE title_id = merge_row.keep_id
      AND source_key = merge_row.source_key;

    SELECT count(*) INTO drop_mappings
    FROM source_title_mappings
    WHERE title_id = merge_row.drop_id
      AND source_key = merge_row.source_key
      AND source_title_id = merge_row.new_url;

    SELECT count(*) INTO total_drop_mappings
    FROM source_title_mappings
    WHERE title_id = merge_row.drop_id;

    SELECT count(*) INTO unexpected_candidates
    FROM mwx_catalog_candidates
    WHERE title_id = merge_row.drop_id
      AND NOT (
          source_key = merge_row.source_key
          AND source_title_id = merge_row.new_url
      );

    IF keep_mappings <> 1
       OR drop_mappings <> 1
       OR total_drop_mappings <> 1
       OR unexpected_candidates <> 0 THEN
        RAISE EXCEPTION
            'Issue %: unexpected duplicate identity state (canonical %, exact %, total %, other candidates %)',
            merge_row.issue_number,
            keep_mappings,
            drop_mappings,
            total_drop_mappings,
            unexpected_candidates;
    END IF;

    INSERT INTO title_genres (title_id, genre_id)
    SELECT merge_row.keep_id, link.genre_id
    FROM title_genres AS link
    WHERE link.title_id = merge_row.drop_id
    ON CONFLICT DO NOTHING;

    DELETE FROM title_genres
    WHERE title_id = merge_row.drop_id;

    INSERT INTO title_authors (title_id, author_id)
    SELECT merge_row.keep_id, link.author_id
    FROM title_authors AS link
    WHERE link.title_id = merge_row.drop_id
    ON CONFLICT DO NOTHING;

    DELETE FROM title_authors
    WHERE title_id = merge_row.drop_id;

    INSERT INTO title_artworks (
        title_id, source_key, source_image_id, image_url, kind,
        sort_order, created_at, updated_at
    )
    SELECT merge_row.keep_id,
           artwork.source_key,
           artwork.source_image_id,
           artwork.image_url,
           artwork.kind,
           artwork.sort_order,
           artwork.created_at,
           artwork.updated_at
    FROM title_artworks AS artwork
    WHERE artwork.title_id = merge_row.drop_id
    ON CONFLICT (title_id, source_key, source_image_id) DO NOTHING;

    UPDATE mwx_catalog_candidates AS candidate
    SET title_id = merge_row.keep_id,
        state = 'imported',
        error = NULL,
        updated_at = now()
    WHERE candidate.source_key = merge_row.source_key
      AND candidate.source_title_id = merge_row.new_url
      AND candidate.title_id = merge_row.drop_id;

    DELETE FROM source_title_mappings
    WHERE title_id = merge_row.drop_id
      AND source_key = merge_row.source_key
      AND source_title_id = merge_row.new_url;

    DELETE FROM title_name_key_queue
    WHERE title_id = merge_row.drop_id;

    DELETE FROM titles
    WHERE id = merge_row.drop_id;
    GET DIAGNOSTICS removed = ROW_COUNT;

    IF removed <> 1 THEN
        RAISE EXCEPTION
            'Issue %: expected one empty duplicate title to be removed, removed %',
            merge_row.issue_number,
            removed;
    END IF;

    RAISE NOTICE
        'Issue % removed empty duplicate title % in favour of %',
        merge_row.issue_number,
        merge_row.drop_id,
        merge_row.keep_id;
END $$;

DO $$
DECLARE
    fix parser_issue_link_fixes%ROWTYPE;
    mapping_count integer;
    moved_releases integer;
    changed_mappings integer;
BEGIN
    FOR fix IN
        SELECT * FROM parser_issue_link_fixes ORDER BY issue_number
    LOOP
        SELECT count(*)
        INTO mapping_count
        FROM source_title_mappings
        WHERE title_id = fix.title_id
          AND source_key = fix.source_key
          AND source_title_id IN (fix.old_url, fix.new_url);

        IF mapping_count <> 1 THEN
            RAISE EXCEPTION
                'Issue %: expected one % mapping for title %, found %',
                fix.issue_number,
                fix.source_key,
                fix.title_id,
                mapping_count;
        END IF;

        IF EXISTS (
            SELECT 1
            FROM source_title_mappings
            WHERE source_key = fix.source_key
              AND source_title_id = fix.new_url
              AND title_id <> fix.title_id
        ) THEN
            RAISE EXCEPTION
                'Issue %: new % identity is already mapped to another title',
                fix.issue_number,
                fix.source_key;
        END IF;

        IF EXISTS (
            SELECT 1
            FROM mwx_catalog_candidates
            WHERE source_key = fix.source_key
              AND source_title_id IN (fix.old_url, fix.new_url)
              AND title_id IS NOT NULL
              AND title_id <> fix.title_id
        ) THEN
            RAISE EXCEPTION
                'Issue %: old or new catalogue candidate belongs to another title',
                fix.issue_number;
        END IF;

        IF EXISTS (
            SELECT 1
            FROM source_releases AS old_release
            JOIN logical_chapters AS chapter
              ON chapter.id = old_release.logical_chapter_id
            JOIN source_releases AS new_release
              ON new_release.source_key = fix.source_key
             AND new_release.source_chapter_id = fix.new_release_prefix
                 || substring(
                     old_release.source_chapter_id
                     FROM length(fix.old_release_prefix) + 1
                 )
             AND new_release.id <> old_release.id
            WHERE chapter.title_id = fix.title_id
              AND old_release.source_key = fix.source_key
              AND left(
                  old_release.source_chapter_id,
                  length(fix.old_release_prefix)
              ) = fix.old_release_prefix
        ) THEN
            RAISE EXCEPTION
                'Issue %: old and new % release identities overlap',
                fix.issue_number,
                fix.source_key;
        END IF;

        UPDATE source_releases AS release
        SET source_chapter_id = fix.new_release_prefix
                || substring(
                    release.source_chapter_id
                    FROM length(fix.old_release_prefix) + 1
                ),
            updated_at = now()
        FROM logical_chapters AS chapter
        WHERE release.logical_chapter_id = chapter.id
          AND chapter.title_id = fix.title_id
          AND release.source_key = fix.source_key
          AND left(
              release.source_chapter_id,
              length(fix.old_release_prefix)
          ) = fix.old_release_prefix;
        GET DIAGNOSTICS moved_releases = ROW_COUNT;

        UPDATE source_title_mappings AS mapping
        SET source_title_id = fix.new_url,
            chapter_refresh_error = NULL,
            chapter_refresh_failed_at = NULL,
            chapters_refreshed_at = NULL,
            updated_at = now()
        WHERE mapping.title_id = fix.title_id
          AND mapping.source_key = fix.source_key
          AND mapping.source_title_id IN (fix.old_url, fix.new_url);
        GET DIAGNOSTICS changed_mappings = ROW_COUNT;

        IF changed_mappings <> 1 THEN
            RAISE EXCEPTION
                'Issue %: expected one mapping update, changed %',
                fix.issue_number,
                changed_mappings;
        END IF;

        DELETE FROM mwx_catalog_candidates AS old_candidate
        WHERE old_candidate.source_key = fix.source_key
          AND old_candidate.source_title_id = fix.old_url
          AND EXISTS (
              SELECT 1
              FROM mwx_catalog_candidates AS new_candidate
              WHERE new_candidate.source_key = fix.source_key
                AND new_candidate.source_title_id = fix.new_url
          );

        UPDATE mwx_catalog_candidates AS candidate
        SET source_title_id = fix.new_url,
            title_id = fix.title_id,
            state = 'imported',
            error = NULL,
            updated_at = now()
        WHERE candidate.source_key = fix.source_key
          AND candidate.source_title_id IN (fix.old_url, fix.new_url);

        UPDATE titles AS title
        SET rating_seed_source_url = fix.new_url
        WHERE title.id = fix.title_id
          AND title.rating_seed_source_url = fix.old_url;

        RAISE NOTICE
            'Issue % moved % title %: 1 mapping updated, % release(s) migrated',
            fix.issue_number,
            fix.source_key,
            fix.title_id,
            moved_releases;
    END LOOP;
END $$;

DO $$
DECLARE
    fix parser_issue_link_fixes%ROWTYPE;
BEGIN
    FOR fix IN
        SELECT * FROM parser_issue_link_fixes ORDER BY issue_number
    LOOP
        IF EXISTS (
            SELECT 1
            FROM source_title_mappings
            WHERE title_id = fix.title_id
              AND source_key = fix.source_key
              AND source_title_id = fix.old_url
        ) OR EXISTS (
            SELECT 1
            FROM source_releases AS release
            JOIN logical_chapters AS chapter
              ON chapter.id = release.logical_chapter_id
            WHERE chapter.title_id = fix.title_id
              AND release.source_key = fix.source_key
              AND left(
                  release.source_chapter_id,
                  length(fix.old_release_prefix)
              ) = fix.old_release_prefix
        ) THEN
            RAISE EXCEPTION
                'Issue %: old % identity remains after repair',
                fix.issue_number,
                fix.source_key;
        END IF;

        IF NOT EXISTS (
            SELECT 1
            FROM source_title_mappings
            WHERE title_id = fix.title_id
              AND source_key = fix.source_key
              AND source_title_id = fix.new_url
              AND chapter_refresh_error IS NULL
              AND chapter_refresh_failed_at IS NULL
        ) THEN
            RAISE EXCEPTION
                'Issue %: repaired mapping is missing or still failed',
                fix.issue_number;
        END IF;
    END LOOP;
END $$;

SELECT fix.issue_number,
       fix.title_id,
       fix.source_key,
       mapping.source_title_id,
       mapping.chapter_refresh_error,
       count(release.id) FILTER (
           WHERE left(
               release.source_chapter_id,
               length(fix.new_release_prefix)
           ) = fix.new_release_prefix
       ) AS migrated_releases,
       count(release.id) FILTER (
           WHERE left(
               release.source_chapter_id,
               length(fix.old_release_prefix)
           ) = fix.old_release_prefix
       ) AS stale_releases
FROM parser_issue_link_fixes AS fix
JOIN source_title_mappings AS mapping
  ON mapping.title_id = fix.title_id
 AND mapping.source_key = fix.source_key
LEFT JOIN logical_chapters AS chapter
  ON chapter.title_id = fix.title_id
LEFT JOIN source_releases AS release
  ON release.logical_chapter_id = chapter.id
 AND release.source_key = fix.source_key
GROUP BY fix.issue_number,
         fix.title_id,
         fix.source_key,
         mapping.source_title_id,
         mapping.chapter_refresh_error
ORDER BY fix.issue_number;

COMMIT;
