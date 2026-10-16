"""Explainable personal discovery built from local reader and catalogue data.

PostgreSQL owns every signal. Redis only stores the finished, versioned row;
losing it changes latency, never meaning. Candidate generation starts from the
indexed genre side of ``title_genres`` and is deliberately bounded before the
Python ranker loads rich title objects.
"""
from __future__ import annotations

from app.services.content_moderation import public_title_clause

import json
import logging
from collections import defaultdict
from dataclasses import dataclass

from redis import asyncio as aioredis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.models.models import (
    Genre,
    Title,
    TitleGenre,
    User,
    UserFavorite,
    UserLibrary,
    UserRating,
    UserRecommendationFeedback,
    UserRecommendationPreference,
)

logger = logging.getLogger(__name__)

CANDIDATE_SCAN_LIMIT = 1200
MAX_TASTE_LABELS = 12
NEGATIVE_SIMILARITY_THRESHOLD = 0.55
NEGATIVE_CLUSTER_THRESHOLD = 0.8
NEGATIVE_CLUSTER_DISMISSALS = 3
MAX_NEGATIVE_PENALTY = 0.65


@dataclass(frozen=True)
class Recommendation:
    title_id: int
    reasons: tuple[str, ...]


class PersonalRecommendationService:
    def __init__(self) -> None:
        self._redis: aioredis.Redis | None = None

    async def _client(self) -> aioredis.Redis:
        if self._redis is None:
            self._redis = aioredis.from_url(
                get_settings().REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
        return self._redis

    @staticmethod
    def _cache_key(user: User, language: str) -> str:
        return (
            f"webmanga:recommendations:v2:{user.id}:"
            f"{user.recommendation_profile_version}:{language}"
        )

    async def _cached(self, user: User, language: str) -> list[Recommendation] | None:
        key = self._cache_key(user, language)
        try:
            value = await (await self._client()).get(key)
            if value is None:
                return None
            return [
                Recommendation(int(item["title_id"]), tuple(item.get("reasons", [])))
                for item in json.loads(value)
            ]
        except (ValueError, TypeError, json.JSONDecodeError):
            logger.warning("Ignoring invalid personal recommendation cache under %s", key)
            return None
        except Exception as exc:
            logger.warning("Personal recommendation cache unavailable: %s", exc)
            return None

    async def _store(self, user: User, language: str, rows: list[Recommendation]) -> None:
        try:
            await (await self._client()).set(
                self._cache_key(user, language),
                json.dumps([
                    {"title_id": row.title_id, "reasons": list(row.reasons)}
                    for row in rows
                ], ensure_ascii=False),
                ex=get_settings().RECOMMENDATIONS_CACHE_TTL,
            )
        except Exception as exc:
            logger.warning("Could not cache personal recommendations: %s", exc)

    async def _taste(
        self, db: AsyncSession, user_id: int
    ) -> tuple[dict[int, float], set[int], list[frozenset[int]]]:
        taste: dict[int, float] = defaultdict(float)
        seen: set[int] = set()

        explicit = (await db.execute(
            select(UserRecommendationPreference.genre_id, UserRecommendationPreference.weight)
            .where(UserRecommendationPreference.user_id == user_id)
        )).all()
        for genre_id, weight in explicit:
            taste[genre_id] += 3.0 * weight

        ratings = (await db.execute(
            select(UserRating.title_id, UserRating.score).where(UserRating.user_id == user_id)
        )).all()
        favorites = set((await db.scalars(
            select(UserFavorite.title_id).where(UserFavorite.user_id == user_id)
        )).all())
        library = (await db.execute(
            select(UserLibrary.title_id, UserLibrary.status).where(UserLibrary.user_id == user_id)
        )).all()

        title_weights: dict[int, float] = defaultdict(float)
        for title_id, score in ratings:
            seen.add(title_id)
            if score >= 7:
                title_weights[title_id] += float(score - 5)
        for title_id in favorites:
            seen.add(title_id)
            title_weights[title_id] += 4.0
        for title_id, status in library:
            seen.add(title_id)
            if status == "completed":
                title_weights[title_id] += 3.0
            elif status == "reading":
                title_weights[title_id] += 1.5

        if title_weights:
            genre_rows = (await db.execute(
                select(TitleGenre.title_id, TitleGenre.genre_id)
                .where(TitleGenre.title_id.in_(title_weights))
            )).all()
            for title_id, genre_id in genre_rows:
                taste[genre_id] += title_weights[title_id]

        dismissed_ids = set((await db.scalars(
            select(UserRecommendationFeedback.title_id)
            .where(UserRecommendationFeedback.user_id == user_id)
        )).all())
        seen.update(dismissed_ids)
        dismissed_genres: dict[int, set[int]] = defaultdict(set)
        if dismissed_ids:
            rows = (await db.execute(
                select(TitleGenre.title_id, TitleGenre.genre_id)
                .where(TitleGenre.title_id.in_(dismissed_ids))
            )).all()
            for title_id, genre_id in rows:
                dismissed_genres[title_id].add(genre_id)
        return dict(taste), seen, [
            frozenset(dismissed_genres[title_id])
            for title_id in dismissed_ids
            if dismissed_genres[title_id]
        ]

    @staticmethod
    def _negative_signal(
        candidate_genres: set[int], dismissed_genres: list[frozenset[int]]
    ) -> tuple[float, bool]:
        """Return a penalty and whether a repeatedly rejected cluster is hidden."""
        similarities = []
        for rejected in dismissed_genres:
            smaller_size = min(len(candidate_genres), len(rejected))
            if not smaller_size:
                continue
            # Imports differ in metadata depth. A seven-label profile fully
            # contained in a fifteen-label profile is still the same cluster.
            similarity = len(candidate_genres & rejected) / smaller_size
            if similarity >= NEGATIVE_SIMILARITY_THRESHOLD:
                similarities.append(similarity)
        if not similarities:
            return 0.0, False
        similarities.sort(reverse=True)
        suppress = sum(
            similarity >= NEGATIVE_CLUSTER_THRESHOLD for similarity in similarities
        ) >= NEGATIVE_CLUSTER_DISMISSALS
        penalty = min(
            MAX_NEGATIVE_PENALTY,
            0.04 * similarities[0] + 0.10 * sum(similarities[1:]),
        )
        return penalty, suppress

    async def ranked(
        self,
        db: AsyncSession,
        user: User,
        *,
        language: str,
        limit: int,
    ) -> tuple[list[Recommendation], bool]:
        cached = await self._cached(user, language)
        if cached is not None:
            return cached[:limit], True

        taste, seen, dismissed_genres = await self._taste(db, user.id)
        if not taste:
            return [], False

        top_taste = dict(sorted(taste.items(), key=lambda item: item[1], reverse=True)[:MAX_TASTE_LABELS])
        query = (
            select(Title)
            .join(TitleGenre, TitleGenre.title_id == Title.id)
            .where(
                TitleGenre.genre_id.in_(top_taste),
                public_title_clause(),
                Title.cover_image.is_not(None),
            )
            .options(selectinload(Title.genres), selectinload(Title.authors))
            .order_by(Title.rating_count.desc(), Title.rating.desc(), Title.id.desc())
            .limit(CANDIDATE_SCAN_LIMIT)
        )
        candidates = (await db.execute(query)).scalars().unique().all()
        genre_rows = await db.execute(select(Genre).where(Genre.id.in_(top_taste)))
        genre_names = {
            genre.id: (genre.name_en if language == "en" else genre.name_ru) or genre.name
            for genre in genre_rows.scalars()
        }
        total_taste = max(sum(top_taste.values()), 1.0)
        scored: list[tuple[float, Title, list[int]]] = []
        for title in candidates:
            if title.id in seen:
                continue
            # Metadata imports know language availability before chapter lists
            # are opened. Locally uploaded titles instead carry exact counts.
            if not title.available_chapter_languages and not title.chapter_counts_by_language:
                continue
            matched = sorted(
                (genre.id for genre in title.genres if genre.id in top_taste),
                key=lambda genre_id: top_taste[genre_id],
                reverse=True,
            )
            if not matched:
                continue
            affinity = sum(top_taste[item] for item in matched) / total_taste
            confidence = min(title.rating_count or 0, 1000) / 1000
            quality = max(0.0, min(title.rating or 0.0, 10.0)) / 10
            negative_penalty, suppress = self._negative_signal(
                {genre.id for genre in title.genres}, dismissed_genres
            )
            if suppress:
                continue
            scored.append((
                affinity + 0.08 * confidence + 0.04 * quality - negative_penalty,
                title,
                matched,
            ))

        scored.sort(key=lambda row: (row[0], row[1].rating_count or 0, row[1].id), reverse=True)
        selected: list[Recommendation] = []
        primary_counts: dict[int, int] = defaultdict(int)
        for _, title, matched in scored:
            primary = matched[0]
            if primary_counts[primary] >= 3:
                continue
            reasons = tuple(genre_names[item] for item in matched[:2] if genre_names.get(item))
            selected.append(Recommendation(title.id, reasons))
            primary_counts[primary] += 1
            if len(selected) >= max(limit, 20):
                break

        await self._store(user, language, selected)
        return selected[:limit], True

    async def titles(self, db: AsyncSession, ranked: list[Recommendation]) -> list[tuple[Title, Recommendation]]:
        if not ranked:
            return []
        result = await db.execute(
            select(Title)
            .where(
                Title.id.in_([item.title_id for item in ranked]),
                public_title_clause(),
            )
            .options(selectinload(Title.genres), selectinload(Title.authors))
        )
        by_id = {title.id: title for title in result.scalars().unique()}
        return [(by_id[item.title_id], item) for item in ranked if item.title_id in by_id]

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


personal_recommendation_service = PersonalRecommendationService()
