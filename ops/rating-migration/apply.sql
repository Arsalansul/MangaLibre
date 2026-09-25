\set ON_ERROR_STOP on

BEGIN;

CREATE TEMP TABLE imported_rating_seeds (
    title_id integer PRIMARY KEY,
    rating_seed double precision,
    rating_seed_count integer NOT NULL,
    rating_seed_source text,
    rating_seed_source_url text,
    rating_seed_checked_at timestamptz NOT NULL,
    CHECK (rating_seed_count >= 0),
    CHECK (rating_seed IS NULL OR rating_seed BETWEEN 0 AND 10),
    CHECK ((rating_seed IS NULL AND rating_seed_count = 0)
        OR (rating_seed IS NOT NULL AND rating_seed_count > 0))
) ON COMMIT DROP;

\copy imported_rating_seeds FROM '/tmp/rating-seeds.csv' WITH (FORMAT csv, HEADER true)

-- Internal title ids are the catalogue identity shared by the local and
-- production databases. Unknown rows are deliberately ignored, so a local
-- title that has not reached production cannot update an unrelated record.
UPDATE titles AS title
SET rating_seed = imported.rating_seed,
    rating_seed_count = imported.rating_seed_count,
    rating_seed_source = imported.rating_seed_source,
    rating_seed_source_url = imported.rating_seed_source_url,
    rating_seed_checked_at = imported.rating_seed_checked_at
FROM imported_rating_seeds AS imported
WHERE title.id = imported.title_id;

-- Preserve every vote already cast on production. The imported value is only
-- the starting weight; the public aggregate is rebuilt from that weight plus
-- the production user_ratings rows.
WITH local_votes AS (
    SELECT title_id, SUM(score)::double precision AS score_sum, COUNT(*)::integer AS vote_count
    FROM user_ratings
    WHERE title_id IN (SELECT title_id FROM imported_rating_seeds)
    GROUP BY title_id
)
UPDATE titles AS title
SET rating_count = title.rating_seed_count + COALESCE(local_votes.vote_count, 0),
    rating = CASE
        WHEN title.rating_seed_count + COALESCE(local_votes.vote_count, 0) = 0 THEN 0
        ELSE ROUND((
            (COALESCE(title.rating_seed, 0) * title.rating_seed_count
             + COALESCE(local_votes.score_sum, 0))
            / (title.rating_seed_count + COALESCE(local_votes.vote_count, 0))
        )::numeric, 1)::double precision
    END
FROM imported_rating_seeds AS imported
LEFT JOIN local_votes ON local_votes.title_id = imported.title_id
WHERE title.id = imported.title_id;

SELECT
    COUNT(*) AS imported_rows,
    COUNT(*) FILTER (WHERE rating_seed_count > 0) AS seeded_rows,
    COUNT(*) FILTER (WHERE rating_seed_count = 0) AS checked_without_rating,
    COUNT(*) FILTER (WHERE NOT EXISTS (
        SELECT 1 FROM titles WHERE titles.id = imported_rating_seeds.title_id
    )) AS missing_on_production
FROM imported_rating_seeds;

COMMIT;
