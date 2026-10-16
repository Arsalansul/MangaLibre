from app.services.content_moderation import public_title_clause
import json
import logging
from dataclasses import dataclass
from typing import Iterable

from redis import asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.models.models import Genre, Title

logger = logging.getLogger(__name__)

# MangaDex stores all of these as tags. The local schema deliberately flattens
# them into Genre, so keep a stable classification here instead of requiring a
# catalog migration merely for recommendations.
GENRE_SLUGS = {
    "action", "adventure", "boys-love", "comedy", "crime", "drama",
    "fantasy", "girls-love", "historical", "horror", "isekai", "magical-girls",
    "mystery", "philosophical", "psychological", "romance", "sci-fi",
    "slice-of-life", "sports", "superhero", "thriller", "tragedy",
}
THEME_FORMAT_SLUGS = {
    "4-koma", "adaptation", "anthology", "award-winning", "doujinshi",
    "fan-colored", "full-color", "long-strip", "official-colored", "oneshot",
    "reincarnation", "time-travel", "video-games", "virtual-reality", "web-comic",
}

WEIGHTS = {
    "tags": 0.45,
    "genres": 0.25,
    "type": 0.12,
    "themes": 0.08,
    "authors": 0.06,
    "year": 0.04,
}
MIN_RELEVANCE = 0.18
BASE_CANDIDATE_LIMIT = 30
CANDIDATE_SCAN_LIMIT = 1200
CACHE_TTL_SECONDS = 6 * 60 * 60


def _jaccard(left: set, right: set) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _slug(value: str | None) -> str:
    return (value or "").strip().lower().replace("_", "-").replace(" ", "-")


def _tag_groups(title: Title) -> tuple[set[str], set[str], set[str]]:
    slugs = {_slug(genre.slug or genre.name) for genre in title.genres}
    genres = slugs & GENRE_SLUGS
    themes = slugs & THEME_FORMAT_SLUGS
    tags = slugs - genres - themes
    return tags, genres, themes


def similarity_score(source: Title, candidate: Title) -> float:
    """Content-only score in [0, 1]; rating/status never affect similarity."""
    source_tags, source_genres, source_themes = _tag_groups(source)
    candidate_tags, candidate_genres, candidate_themes = _tag_groups(candidate)
    source_authors = {author.id or _slug(author.name) for author in source.authors}
    candidate_authors = {author.id or _slug(author.name) for author in candidate.authors}

    year_score = 0.0
    if source.year is not None and candidate.year is not None:
        # A five-year window decays smoothly; older works may still match via content.
        year_score = max(0.0, 1.0 - abs(source.year - candidate.year) / 5.0)

    return (
        WEIGHTS["tags"] * _jaccard(source_tags, candidate_tags)
        + WEIGHTS["genres"] * _jaccard(source_genres, candidate_genres)
        + WEIGHTS["type"] * float(bool(source.type) and source.type == candidate.type)
        + WEIGHTS["themes"] * _jaccard(source_themes, candidate_themes)
        + WEIGHTS["authors"] * _jaccard(source_authors, candidate_authors)
        + WEIGHTS["year"] * year_score
    )


@dataclass(frozen=True)
class RankedTitle:
    title_id: int
    score: float
    rating: float
    status_match: bool


class SimilarTitlesService:
    def __init__(self) -> None:
        self._redis: aioredis.Redis | None = None
        self._settings = get_settings()

    async def _client(self) -> aioredis.Redis:
        if self._redis is None:
            self._redis = aioredis.from_url(
                self._settings.REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
        return self._redis

    async def _cached_ids(self, source_id: int) -> list[int] | None:
        try:
            value = await (await self._client()).get(f"webmanga:similar:v1:{source_id}")
            return [int(item) for item in json.loads(value)] if value else None
        except Exception as exc:
            logger.warning("Similar-title cache read failed: %s", exc)
            return None

    async def _cache_ids(self, source_id: int, ids: list[int]) -> None:
        try:
            await (await self._client()).set(
                f"webmanga:similar:v1:{source_id}",
                json.dumps(ids),
                ex=CACHE_TTL_SECONDS,
            )
        except Exception as exc:
            logger.warning("Similar-title cache write failed: %s", exc)

    async def ranked_base_ids(self, db: AsyncSession, source: Title) -> list[int]:
        cached = await self._cached_ids(source.id)
        if cached is not None:
            return cached

        # Never materialise the full MangaDex-sized catalogue merely to render
        # one title page.  A shared genre is a cheap candidate prefilter; the
        # weighted Python score still makes the final relevance decision.
        source_genre_ids = [genre.id for genre in source.genres if genre.id is not None]
        query = (
            select(Title)
            .where(
                Title.id != source.id,
                public_title_clause(),
            )
            .options(selectinload(Title.genres), selectinload(Title.authors))
            .order_by(Title.rating.desc(), Title.id.desc())
            .limit(CANDIDATE_SCAN_LIMIT)
        )
        if source_genre_ids:
            query = query.join(Title.genres).where(Genre.id.in_(source_genre_ids))
        elif source.type:
            query = query.where(Title.type == source.type)
        result = await db.execute(query)
        ranked = []
        for candidate in result.scalars().unique():
            score = similarity_score(source, candidate)
            if score >= MIN_RELEVANCE:
                ranked.append(RankedTitle(
                    title_id=candidate.id,
                    score=score,
                    rating=candidate.rating or 0.0,
                    status_match=bool(source.status) and candidate.status == source.status,
                ))
        # Rating/status are deliberately only tie-breakers after content score.
        ranked.sort(
            key=lambda item: (item.score, item.rating, item.status_match, -item.title_id),
            reverse=True,
        )
        ids = [item.title_id for item in ranked[:BASE_CANDIDATE_LIMIT]]
        await self._cache_ids(source.id, ids)
        return ids

    async def titles_by_rank(
        self,
        db: AsyncSession,
        ranked_ids: Iterable[int],
        excluded_ids: set[int],
        limit: int,
    ) -> list[Title]:
        selected_ids = [item for item in ranked_ids if item not in excluded_ids][:limit]
        if not selected_ids:
            return []
        result = await db.execute(
            select(Title)
            .where(Title.id.in_(selected_ids), public_title_clause())
            .options(selectinload(Title.genres), selectinload(Title.authors))
        )
        by_id = {title.id: title for title in result.scalars().unique()}
        return [by_id[item] for item in selected_ids if item in by_id]


similar_titles_service = SimilarTitlesService()
